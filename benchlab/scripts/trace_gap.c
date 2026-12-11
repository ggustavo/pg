/*
 * trace_gap.c -- core of trace_gap.py (EXP-18, test only).
 *
 * Reads the 24-byte access records written by pbm_debug_trace_dir, merges the
 * per-process files by timestamp, replays the sequence with OPT (Belady,
 * demand paging, empty cache at start) and crosses, for every access to a
 * user relation, three facts: did the real server miss (found = 0), does OPT
 * hit, and why did the server miss (autopsy miss code in the pad byte).
 *
 * Output: one record per line, tab separated:
 *   S  <name> <value>                          scalars
 *   T0 <age bucket> <acc> <pbm hit> <opt hit> <opt only> <pbm only>
 *   T1 <category> <age bucket> <opt hit 0|1> <misses of the server>
 *   T3 <category> <evict-time code 0-3> <count>  (misses OPT avoids, age 1-10 s)
 * Usage: trace_gap <buffers> <relmap file | -> <file.trc>...
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct
{
	uint64_t ts;
	uint32_t db, rel, blk;
	uint8_t fork, found, strat, pad;
} Rec;

#define NEVER 0xFFFFFFFFu

/* ---- relation map ---- */
static uint32_t *relset;
static size_t nrel;

static int
cmp_u32(const void *a, const void *b)
{
	uint32_t x = *(const uint32_t *) a, y = *(const uint32_t *) b;

	return x < y ? -1 : x > y;
}

static int
is_user(uint32_t rel)
{
	if (relset == NULL)
		return rel >= 16384;
	return bsearch(&rel, relset, nrel, sizeof(uint32_t), cmp_u32) != NULL;
}

/* ---- page hash: (db, rel, fork, blk) -> id ---- */
typedef struct
{
	uint64_t hi, lo;			/* hi = db<<32|rel, lo = fork<<32|blk; id+1 in id1 */
	uint32_t id1;
} Slot;
static Slot *tab;
static size_t tabcap, tabn;

static inline uint64_t
hash64(uint64_t a, uint64_t b)
{
	uint64_t h = a * 0x9E3779B97F4A7C15ull ^ (b + 0x7F4A7C15ull) * 0xC2B2AE3D27D4EB4Full;

	h ^= h >> 29;
	h *= 0xBF58476D1CE4E5B9ull;
	h ^= h >> 32;
	return h;
}

static void tab_grow(void);
static uint8_t *id_user;
static size_t id_cap;

static uint32_t
page_id(uint64_t hi, uint64_t lo, uint32_t rel)
{
	size_t i;

	if ((tabn + 1) * 2 > tabcap)
		tab_grow();
	i = hash64(hi, lo) & (tabcap - 1);
	while (tab[i].id1)
	{
		if (tab[i].hi == hi && tab[i].lo == lo)
			return tab[i].id1 - 1;
		i = (i + 1) & (tabcap - 1);
	}
	tab[i].hi = hi;
	tab[i].lo = lo;
	tab[i].id1 = (uint32_t) ++tabn;
	if (tabn > id_cap)
	{
		id_cap = id_cap ? id_cap * 2 : 1 << 20;
		id_user = realloc(id_user, id_cap);
		if (!id_user)
			exit(3);
	}
	id_user[tabn - 1] = is_user(rel);
	return tabn - 1;
}

static void
tab_grow(void)
{
	size_t oc = tabcap, i;
	Slot *old = tab;

	tabcap = oc ? oc * 2 : 1 << 22;
	tab = calloc(tabcap, sizeof(Slot));
	if (!tab)
		exit(3);
	for (i = 0; i < oc; i++)
		if (old[i].id1)
		{
			size_t j = hash64(old[i].hi, old[i].lo) & (tabcap - 1);

			while (tab[j].id1)
				j = (j + 1) & (tabcap - 1);
			tab[j] = old[i];
		}
	free(old);
}

/* ---- k-way merge of files ---- */
typedef struct
{
	FILE *f;
	Rec cur;
	int ok;
} Src;

static int
src_next(Src *s)
{
	s->ok = fread(&s->cur, sizeof(Rec), 1, s->f) == 1;	/* partial tail dropped */
	return s->ok;
}

/* ---- OPT heap (max-heap on next use) ---- */
typedef struct
{
	uint32_t nx, id;
} HE;
static HE *heap;
static size_t hn, hcap;

static inline void
hpush(uint32_t nx, uint32_t id)
{
	size_t i = hn++;

	if (hn > hcap)
	{
		hcap = hcap ? hcap * 2 : 1024;
		heap = realloc(heap, hcap * sizeof(HE));
		if (!heap)
			exit(3);
	}
	while (i > 0)
	{
		size_t p = (i - 1) / 2;

		if (heap[p].nx >= nx)
			break;
		heap[i] = heap[p];
		i = p;
	}
	heap[i].nx = nx;
	heap[i].id = id;
}

static inline HE
hpop(void)
{
	HE top = heap[0], last = heap[--hn];
	size_t i = 0;

	for (;;)
	{
		size_t c = 2 * i + 1;

		if (c >= hn)
			break;
		if (c + 1 < hn && heap[c + 1].nx > heap[c].nx)
			c++;
		if (heap[c].nx <= last.nx)
			break;
		heap[i] = heap[c];
		i = c;
	}
	if (hn > 0)
		heap[i] = last;
	return top;
}


/* age since the previous access to the same page */
#define NB 7
static int
bucket(uint64_t dt_ns, int first)
{
	double s = dt_ns / 1e9;

	if (first)
		return 0;
	if (s < 1)
		return 1;
	if (s < 10)
		return 2;
	if (s < 60)
		return 3;
	if (s < 120)
		return 4;
	if (s < 240)
		return 5;
	return 6;
}

/* miss categories (see trace_gap.py for the names) */
#define NCAT 8
enum {C_GROUP, C_EARLY, C_LATE, C_NOREQ, C_RND, C_FIRST, C_GHOSTLOST, C_NOCODE};

static int
category(uint8_t pad, int first)
{
	int cls;

	if (!(pad & 0x80))
		return C_NOCODE;		/* trace without autopsy code */
	cls = pad & 7;
	if (cls == 7)
		return first ? C_FIRST : C_GHOSTLOST;
	if (pad & 0x10)
		return C_GROUP;
	if (cls == 0)
		return C_NOREQ;
	if (cls == 4)
		return C_RND;
	return (pad & 0x08) ? C_EARLY : C_LATE;
}

int
main(int argc, char **argv)
{
	uint32_t nbuf;
	int nsrc = argc - 3, i;
	Src *src;
	uint32_t *ids = NULL, *nxt;
	uint8_t *fl = NULL, *pd = NULL;	/* fl: bit0 user, bit1 found */
	uint64_t *ts = NULL;
	size_t n = 0, cap = 0, k;
	uint32_t nd, d;
	uint8_t *ohit;

	if (argc < 4)
	{
		fprintf(stderr, "usage: %s buffers relmap|- file.trc...\n", argv[0]);
		return 2;
	}
	nbuf = (uint32_t) strtoul(argv[1], NULL, 10);
	if (strcmp(argv[2], "-") != 0)
	{
		FILE *f = fopen(argv[2], "r");
		char line[256];
		size_t c = 0;

		if (!f)
		{
			perror("relmap");
			return 2;
		}
		while (fgets(line, sizeof(line), f))
		{
			char *e;
			unsigned long v = strtoul(line, &e, 10);

			if (e == line)
				continue;
			if (nrel == c)
			{
				c = c ? c * 2 : 1024;
				relset = realloc(relset, c * sizeof(uint32_t));
			}
			relset[nrel++] = (uint32_t) v;
		}
		fclose(f);
		qsort(relset, nrel, sizeof(uint32_t), cmp_u32);
		if (nrel == 0)
		{
			fprintf(stderr, "relmap is empty\n");
			return 2;
		}
	}

	src = calloc(nsrc, sizeof(Src));
	for (i = 0; i < nsrc; i++)
	{
		src[i].f = fopen(argv[3 + i], "rb");
		if (!src[i].f)
		{
			perror(argv[3 + i]);
			return 2;
		}
		setvbuf(src[i].f, NULL, _IOFBF, 1 << 20);
		src_next(&src[i]);
	}

	/* merge by timestamp, assign page ids */
	for (;;)
	{
		int best = -1;
		Rec *r;
		uint32_t id;

		for (i = 0; i < nsrc; i++)
			if (src[i].ok && (best < 0 || src[i].cur.ts < src[best].cur.ts))
				best = i;
		if (best < 0)
			break;
		r = &src[best].cur;
		if (n == cap)
		{
			cap = cap ? cap * 2 : 1 << 22;
			ids = realloc(ids, cap * sizeof(uint32_t));
			fl = realloc(fl, cap);
			pd = realloc(pd, cap);
			ts = realloc(ts, cap * sizeof(uint64_t));
			if (!ids || !fl || !pd || !ts)
				exit(3);
		}
		id = page_id(((uint64_t) r->db << 32) | r->rel,
					 ((uint64_t) r->fork << 32) | r->blk, r->rel);
		ids[n] = id;
		fl[n] = (id_user[id] ? 1 : 0) | (r->found ? 2 : 0);
		pd[n] = r->pad;
		ts[n] = r->ts;
		n++;
		src_next(&src[best]);
	}
	for (i = 0; i < nsrc; i++)
		fclose(src[i].f);
	if (n >= NEVER)
	{
		fprintf(stderr, "too many accesses\n");
		return 3;
	}
	nd = (uint32_t) tabn;
	free(tab);

	/* next use of each access */
	{
		uint32_t *last = malloc((size_t) nd * sizeof(uint32_t));

		nxt = malloc(n * sizeof(uint32_t));
		for (d = 0; d < nd; d++)
			last[d] = NEVER;
		for (k = n; k-- > 0;)
		{
			nxt[k] = last[ids[k]];
			last[ids[k]] = (uint32_t) k;
		}
		free(last);
	}

	/* OPT with one label per access */
	ohit = calloc(n, 1);
	{
		uint8_t *res = calloc(nd, 1);
		uint32_t *cur = malloc((size_t) nd * sizeof(uint32_t));
		uint32_t *rl = malloc((size_t) nbuf * sizeof(uint32_t));
		uint32_t *rpos = malloc((size_t) nd * sizeof(uint32_t));
		uint32_t nres = 0;

		for (k = 0; k < n; k++)
		{
			uint32_t id = ids[k];

			if (res[id])
				ohit[k] = 1;
			else
			{
				if (nres == nbuf)
				{
					for (;;)
					{
						HE e = hpop();

						if (res[e.id] && cur[e.id] == e.nx)
						{
							uint32_t p = rpos[e.id], l = rl[--nres];

							res[e.id] = 0;
							rl[p] = l;
							rpos[l] = p;
							break;
						}
					}
				}
				res[id] = 1;
				rpos[id] = nres;
				rl[nres++] = id;
			}
			cur[id] = nxt[k];
			hpush(nxt[k], id);
			if (hn > 8 * (size_t) nbuf + 1024)
			{
				uint32_t j;

				hn = 0;
				for (j = 0; j < nres; j++)
					hpush(cur[rl[j]], rl[j]);
			}
		}
		free(res); free(cur); free(rl); free(rpos); free(heap);
	}
	free(nxt);

	/* tables */
	{
		uint64_t acc[NB] = {0}, ph[NB] = {0}, oh[NB] = {0}, gain[NB] = {0}, loss[NB] = {0};
		uint64_t t1[NCAT][NB][2] = {{{0}}};
		uint64_t t3[NCAT][4] = {{0}};
		uint64_t *lastts = calloc(nd, sizeof(uint64_t));
		uint8_t *seen = calloc(nd, 1);
		uint64_t nuser = 0, nmiss_nocode = 0, ncoded = 0, nmiss = 0;
		int b, c, o;

		for (k = 0; k < n; k++)
		{
			uint32_t id = ids[k];
			int first = !seen[id];
			int p, bk;

			bk = bucket(ts[k] - lastts[id], first);
			seen[id] = 1;
			lastts[id] = ts[k];
			if (!(fl[k] & 1))
				continue;
			nuser++;
			p = (fl[k] & 2) ? 1 : 0;
			o = ohit[k];
			acc[bk]++;
			ph[bk] += p;
			oh[bk] += o;
			gain[bk] += (o && !p);
			loss[bk] += (p && !o);
			if (!p)
			{
				c = category(pd[k], first);
				nmiss++;
				if (c == C_NOCODE)
					nmiss_nocode++;
				else
					ncoded++;
				t1[c][bk][o]++;
				if (o && bk == 2)
					t3[c][(pd[k] >> 5) & 3]++;
			}
		}
		printf("S\taccesses_total\t%zu\n", n);
		printf("S\taccesses_user\t%llu\n", (unsigned long long) nuser);
		printf("S\tdistinct_pages_total\t%u\n", nd);
		printf("S\tserver_misses_user\t%llu\n", (unsigned long long) nmiss);
		printf("S\tmisses_with_code\t%llu\n", (unsigned long long) ncoded);
		printf("S\tmisses_without_code\t%llu\n", (unsigned long long) nmiss_nocode);
		for (b = 0; b < NB; b++)
			printf("T0\t%d\t%llu\t%llu\t%llu\t%llu\t%llu\n", b,
				   (unsigned long long) acc[b], (unsigned long long) ph[b],
				   (unsigned long long) oh[b], (unsigned long long) gain[b],
				   (unsigned long long) loss[b]);
		for (c = 0; c < NCAT; c++)
			for (b = 0; b < NB; b++)
				for (o = 0; o < 2; o++)
					printf("T1\t%d\t%d\t%d\t%llu\n", c, b, o, (unsigned long long) t1[c][b][o]);
		for (c = 0; c < NCAT; c++)
			for (b = 0; b < 4; b++)
				printf("T3\t%d\t%d\t%llu\n", c, b, (unsigned long long) t3[c][b]);
	}
	return 0;
}
