/**
 * Formats an ISO date string, timestamp, or Date into an unambiguous short date
 * (e.g. "Dec 17, 2026"). Falls back to the raw string if invalid.
 */
export function formatDate(value: string | number | Date): string {
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) {
    return typeof value === 'string' ? value : '';
  }
  return new Intl.DateTimeFormat('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  }).format(date);
}

/**
 * Formats a count with a simple singular/plural noun (e.g. "1 part", "4 parts").
 */
export function pluralize(count: number, singular: string, plural?: string): string {
  return `${count} ${count === 1 ? singular : (plural ?? `${singular}s`)}`;
}
