-- Q1alt (author's BenchBase, Q1alt.java) with a fixed shipdate range, for EXPLAIN checks only
SELECT
   l_returnflag,
   l_linestatus,
   SUM(l_quantity) AS sum_qty,
   SUM(l_extendedprice) AS sum_base_price,
   SUM(l_extendedprice * (1 - l_discount)) AS sum_disc_price,
   SUM(l_extendedprice * (1 - l_discount) * (1 + l_tax)) AS sum_charge,
   AVG(l_quantity) AS avg_qty,
   AVG(l_extendedprice) AS avg_price,
   AVG(l_discount) AS avg_disc,
   COUNT(*) AS count_order
FROM
   lineitem
WHERE
   l_shipdate between DATE '1994-01-01' and DATE '1995-12-22'
GROUP BY
   l_returnflag,
   l_linestatus
ORDER BY
   l_returnflag,
   l_linestatus;
