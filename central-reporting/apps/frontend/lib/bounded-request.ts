/** Bound the whole operation, including auth acquisition and body parsing. */
export async function boundedRequest<T>(
  run: (signal: AbortSignal) => Promise<T>, timeoutMs = 40_000,
): Promise<T> {
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const deadline = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      reject(new Error("The request timed out. Please retry; if this continues, check that the backend is running."));
      controller.abort();
    }, timeoutMs);
  });
  try {
    return await Promise.race([run(controller.signal), deadline]);
  } finally {
    clearTimeout(timer);
  }
}
