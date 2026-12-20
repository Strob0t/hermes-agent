import { $count, readCount } from './store'

declare function useStore<T>(store: { get: () => T }): T

export function useDoubled(): number {
  const count = useStore($count)

  return doubled(count)
}

function doubled(_count: number): number {
  return readCount() * 2
}

export function useAllowed(): number {
  // usestore-stale-allow: fixture of a reviewed safe site
  useStore($count)

  return readCount()
}
