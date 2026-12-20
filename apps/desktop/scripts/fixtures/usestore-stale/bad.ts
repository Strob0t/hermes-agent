import { $count, readCount } from './store'

declare function useStore<T>(store: { get: () => T }): T

export function useDoubled(): number {
  useStore($count)

  return readCount() * 2
}
