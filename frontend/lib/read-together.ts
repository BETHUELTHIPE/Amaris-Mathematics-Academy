export type Read = { status: number; data: unknown };

/**
 * Reads that are asked for at the same moment go out in one request. Every read still gets its own
 * answer, and one that fails leaves the others alone. `ready` is awaited first, so that whatever is
 * asked for in the meantime joins in.
 */
export function readTogether<Name extends string>(
  ready: () => Promise<unknown>, send: (names: Name[]) => Promise<Partial<Record<Name, Read>>>,
) {
  let next: { names: Set<Name>; reads: Promise<Partial<Record<Name, Read>>> } | null = null;

  async function collect(names: Set<Name>) {
    try {
      await ready();
      await new Promise((resolve) => setTimeout(resolve, 0));
    } finally {
      next = null;
    }
    return send([...names].sort());
  }

  return async function read<T>(name: Name): Promise<T> {
    if (!next) {
      const names = new Set<Name>();
      next = { names, reads: collect(names) };
    }
    const { names, reads } = next;
    names.add(name);
    const answer = (await reads)[name];
    if (answer?.status !== 200) throw new Error(`Student API request failed (${answer?.status}): ${name}`);
    return answer.data as T;
  };
}
