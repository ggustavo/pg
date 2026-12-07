-- Q6alt (author's BenchBase, Q6alt.java) with fixed dates and discount/quantity, for EXPLAIN checks only
SELECT
   SUM(l_extendedprice * l_discount) AS revenue
FROM
   lineitem
WHERE
   l_shipdate >= DATE '1994-01-01'
   AND l_shipdate < DATE '1995-12-22'
   AND l_discount BETWEEN 0.05 - 0.01 AND 0.05 + 0.01
   AND l_quantity < 24;
