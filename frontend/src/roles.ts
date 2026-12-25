export function isManager(role?: string | null): boolean {
  return role === "admin" || role === "manager";
}

export function canRequest(role?: string | null): boolean {
  return role === "admin" || role === "manager" || role === "requester";
}
