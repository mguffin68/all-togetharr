export type MinimumAvailability = "announced" | "in_cinemas" | "released";

export const AVAILABILITY_LABELS: Record<MinimumAvailability, string> = {
  announced: "Announced",
  in_cinemas: "In cinemas",
  released: "Released",
};

export function availabilityLabel(value: MinimumAvailability): string {
  return AVAILABILITY_LABELS[value];
}

export const AVAILABILITY_OPTIONS: { value: MinimumAvailability; label: string }[] = [
  { value: "announced", label: "Announced" },
  { value: "in_cinemas", label: "In cinemas" },
  { value: "released", label: "Released" },
];

export function formatReleaseDate(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString();
}
