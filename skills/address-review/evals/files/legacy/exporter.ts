export function exportRows(rows: unknown[]): string {
  const out: string[] = [];
  rows.forEach((row) => out.push(JSON.stringify(row)));
  return out.join("\n");
}
