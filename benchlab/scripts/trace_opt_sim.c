/*
 * trace_opt_sim.c -- core of trace_opt.py (EXP-17, test only).
 *
 * Reads the 24-byte access records written by pbm_debug_trace_dir, merges the
 * per-process files by timestamp, and replays the sequence on a cache of N
 * buffers with demand paging: OPT (Belady), LRU and the PostgreSQL CLOCK.
 * Prints key=value lines.  Usage:
 *   trace_opt_sim <buffers> <relmap file | -> <file.trc>...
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

int
main(int argc, char **argv)
{
	uint32_t nbuf;
	int nsrc = argc - 3, i;
	Src *src;
	uint32_t *ids, *nxt;
	uint8_t *fl;				/* bit0 user, bit1 found, bit2 strat */
	size_t n = 0, cap = 0;
	uint64_t acc_user = 0, found_user = 0, found_tot = 0, strat = 0, strat_user = 0;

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

	/* pass 1: merge, assign page ids */
	ids = NULL;
	fl = NULL;
	for (;;)
	{
		int best = -1;
		Rec *r;
		uint32_t id;
		uint8_t f;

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
			if (!ids || !fl)
				exit(3);
		}
		id = page_id(((uint64_t) r->db << 32) | r->rel,
					 ((uint64_t) r->fork << 32) | r->blk, r->rel);
		f = (id_user[id] ? 1 : 0) | (r->found ? 2 : 0) | (r->strat ? 4 : 0);
		ids[n] = id;
		fl[n] = f;
		n++;
		if (f & 1)
		{
			acc_user++;
			found_user += r->found;
			strat_user += r->strat;
		}
		found_tot += r->found;
		strat += r->strat;
		src_next(&src[best]);
	}
	for (i = 0; i < nsrc; i++)
		fclose(src[i].f);
	if (n >= NEVER)
	{
		fprintf(stderr, "too many accesses\n");
		return 3;
	}

	{
		uint32_t nd = (uint32_t) tabn;
		uint64_t dist_user = 0;
		uint32_t d;
		uint32_t *last = malloc((size_t) nd * sizeof(uint32_t));
		size_t k;

		free(tab);
		for (d = 0; d < nd; d++)
			dist_user += id_user[d];

		/* next use of each access */
		nxt = malloc(n * sizeof(uint32_t));
		for (d = 0; d < nd; d++)
			last[d] = NEVER;
		for (k = n; k-- > 0;)
		{
			nxt[k] = last[ids[k]];
			last[ids[k]] = (uint32_t) k;
		}

		/* ---------------- OPT ---------------- */
		{
			uint8_t *res = calloc(nd, 1);
			uint32_t *cur = malloc((size_t) nd * sizeof(uint32_t));
			uint32_t *rl = malloc((size_t) nbuf * sizeof(uint32_t));	/* resident list */
			uint32_t *rpos = malloc((size_t) nd * sizeof(uint32_t));
			uint32_t nres = 0;
			uint64_t hu = 0, ht = 0;

			for (k = 0; k < n; k++)
			{
				uint32_t id = ids[k];

				if (res[id])
				{
					ht++;
					hu += fl[k] & 1;
				}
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
			printf("opt_hits_user=%llu\nopt_hits_total=%llu\n",
				   (unsigned long long) hu, (unsigned long long) ht);
			free(res); free(cur); free(rl); free(rpos); free(heap);
		}
		free(nxt);

		/* ---------------- LRU ---------------- */
		{
			uint32_t *pv = malloc((size_t) nd * sizeof(uint32_t));
			uint32_t *nx = malloc((size_t) nd * sizeof(uint32_t));
			uint8_t *res = calloc(nd, 1);
			uint32_t head = NEVER, tail = NEVER, nres = 0;	/* head = MRU */
			uint64_t hu = 0, ht = 0;

			for (k = 0; k < n; k++)
			{
				uint32_t id = ids[k];

				if (res[id])
				{
					ht++;
					hu += fl[k] & 1;
					if (head == id)
						continue;
					/* unlink */
					if (pv[id] != NEVER) nx[pv[id]] = nx[id];
					if (nx[id] != NEVER) pv[nx[id]] = pv[id]; else tail = pv[id];
				}
				else
				{
					if (nres == nbuf)
					{
						uint32_t v = tail;

						tail = pv[v];
						if (tail != NEVER) nx[tail] = NEVER; else head = NEVER;
						res[v] = 0;
						nres--;
					}
					res[id] = 1;
					nres++;
				}
				pv[id] = NEVER;
				nx[id] = head;
				if (head != NEVER) pv[head] = id;
				head = id;
				if (tail == NEVER) tail = id;
			}
			printf("lru_hits_user=%llu\nlru_hits_total=%llu\n",
				   (unsigned long long) hu, (unsigned long long) ht);
			free(pv); free(nx); free(res);
		}

		/* ---------------- CLOCK (PG: usage count up to 5) ---------------- */
		{
			int32_t *slot = malloc((size_t) nd * sizeof(int32_t));
			uint32_t *sp = malloc((size_t) nbuf * sizeof(uint32_t));	/* page in slot */
			uint8_t *uc = calloc(nbuf, 1);
			uint32_t used = 0, hand = 0;
			uint64_t hu = 0, ht = 0;

			memset(slot, 0xFF, (size_t) nd * sizeof(int32_t));
			for (k = 0; k < n; k++)
			{
				uint32_t id = ids[k];
				int32_t s = slot[id];

				if (s >= 0)
				{
					ht++;
					hu += fl[k] & 1;
					if (uc[s] < 5)
						uc[s]++;
					continue;
				}
				if (used < nbuf)
					s = used++;
				else
				{
					for (;;)
					{
						if (uc[hand] == 0)
							break;
						uc[hand]--;
						hand = (hand + 1 == nbuf) ? 0 : hand + 1;
					}
					s = hand;
					slot[sp[s]] = -1;
					hand = (hand + 1 == nbuf) ? 0 : hand + 1;
				}
				sp[s] = id;
				uc[s] = 1;
				slot[id] = s;
			}
			printf("clock_hits_user=%llu\nclock_hits_total=%llu\n",
				   (unsigned long long) hu, (unsigned long long) ht);
		}

		printf("accesses_total=%zu\naccesses_user=%llu\ndistinct_total=%u\ndistinct_user=%llu\n"
			   "found_total=%llu\nfound_user=%llu\nstrategy_total=%llu\nstrategy_user=%llu\n",
			   n, (unsigned long long) acc_user, nd, (unsigned long long) dist_user,
			   (unsigned long long) found_tot, (unsigned long long) found_user,
			   (unsigned long long) strat, (unsigned long long) strat_user);
	}
	return 0;
}
