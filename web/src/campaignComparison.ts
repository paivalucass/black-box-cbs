type Rank = 'best' | 'worst'

export function comparisonHighlights<Row>(
  rows: Row[],
  score: (row: Row) => number | null | undefined,
  feasibleRate: (row: Row) => number = () => 0,
): Map<Row, Rank> {
  const scored = rows.flatMap(row => {
    const value = score(row)
    return typeof value === 'number' && Number.isFinite(value)
      ? [{ row, score: value, feasibleRate: feasibleRate(row) }]
      : []
  })
  const compare = (a: typeof scored[number], b: typeof scored[number]) =>
    b.feasibleRate - a.feasibleRate || a.score - b.score
  scored.sort(compare)

  const highlights = new Map<Row, Rank>()
  const best = scored[0]
  const worst = scored.at(-1)
  if (!best || !worst || compare(best, worst) === 0) return highlights

  for (const result of scored) {
    if (compare(result, best) === 0) highlights.set(result.row, 'best')
    if (compare(result, worst) === 0) highlights.set(result.row, 'worst')
  }
  return highlights
}
