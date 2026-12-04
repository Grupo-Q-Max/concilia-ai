/** Accounting dates represent a calendar day without a time zone. */
export function accountingDateMs(value?: string | null): number | null {
  const raw = value?.trim();
  if (!raw) return null;
  const iso = raw.match(/^(\d{4})-(\d{1,2})-(\d{1,2})(?=$|[T\s])/);
  const br = raw.match(/^(\d{1,2})[/-](\d{1,2})[/-](\d{4})(?=$|[T\s])/);
  if (!iso && !br) return null;
  const [, year, month, day] = (iso ?? [raw, br![3], br![2], br![1]]).map(Number);
  const instant = Date.UTC(year, month - 1, day);
  const date = new Date(instant);
  return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day
    ? instant
    : null;
}

export function formatAccountingDate(value?: string | null): string {
  const instant = accountingDateMs(value);
  if (instant === null) return value?.trim() || "—";
  const [year, month, day] = new Date(instant).toISOString().slice(0, 10).split("-");
  return [day, month, year].join("/");
}
