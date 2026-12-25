export class ApiError extends Error {
  constructor(public status: number, message: string, public code?: string) {
    super(message);
    this.name = "ApiError";
  }
}

function extractDetail(body: unknown): string {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (Array.isArray(detail)) return "Check the name and password.";
    if (typeof detail === "string") return detail;
  }
  return "";
}

function extractCode(body: unknown): string | undefined {
  if (body && typeof body === "object" && "code" in body) {
    const code = (body as { code: unknown }).code;
    if (typeof code === "string") return code;
  }
  return undefined;
}

export async function fetchApi(path: string, options?: RequestInit): Promise<unknown> {
  const hasBody = options?.body != null && options?.body !== "";

  try {
    const res = await fetch(path, {
      ...options,
      ...(hasBody ? { headers: { "Content-Type": "application/json" } } : {}),
    });

    if (!res.ok) {
      let message = "API error";
      let code: string | undefined;
      try {
        const text = await res.text();
        if (text) {
          const body = JSON.parse(text);
          const detail = extractDetail(body);
          if (detail) message = detail;
          code = extractCode(body);
        }
      } catch {
        /* ignore */
      }
      throw new ApiError(res.status, message, code);
    }

    if (res.status === 204) return null;

    const text = await res.text();
    if (!text) return null;
    return JSON.parse(text);
  } catch (err) {
    if (err instanceof ApiError) throw err;
    if (err instanceof TypeError) {
      throw new ApiError(0, "Can't reach the server. Check that the backend is running.");
    }
    throw err;
  }
}
