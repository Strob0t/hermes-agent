import { useStore } from '@nanostores/react'

import { sessionShouldHaveTranscript } from '@/app/session/hooks/use-session-actions/utils'
import { $sessionTileDragging, $sessionTileEdgeHover } from '@/components/pane-shell/tree/store'
import { $webappSignedOut } from '@/store/boot'
import { sessionMatchesStoredId } from '@/store/session'
import { isWatchWindow } from '@/store/windows'
import type { SessionInfo } from '@/types/hermes'

import type { DragKind } from './hooks/use-file-drop-zone'
import { routedSessionIsLoading } from './thread-loading'

interface ShowChatBarOptions {
  resumeExhausted: boolean
  /** The route may still become a plugin page (first disk plugin scan). */
  routePendingPluginScan?: boolean
}

// Hide the composer only in the exhausted error state (no live runtime to send
// to until a retry rebinds one), in watch windows (pure spectators of a
// subagent run driven elsewhere) and in a signed-out Webapp tab (its sign-in
// view covers the page and nothing it typed could reach the gateway; the thread
// drops its messages there too). A chat switch keeps it: the docked bar must
// not unmount and pop back in while the next transcript loads — that was the
// HADESK-620 flicker. A route that waits for the first plugin scan is no chat
// yet, so it has no composer.
export function useShowChatBar({ resumeExhausted, routePendingPluginScan = false }: ShowChatBarOptions): boolean {
  const signedOut = useStore($webappSignedOut)

  return !(resumeExhausted || routePendingPluginScan || signedOut || isWatchWindow())
}

export function sessionHasHistory(sessions: readonly SessionInfo[], id: null | string): boolean {
  return Boolean(id && sessions.some(row => sessionMatchesStoredId(row, id) && sessionShouldHaveTranscript(row)))
}

interface RouteLoadingOptions {
  activeSessionId: null | string
  messagesEmpty: boolean
  resumeExhausted: boolean
  routedSessionId: null | string
  routePendingPluginScan: boolean
  routeSessionMismatch: boolean
  sessions: readonly SessionInfo[]
}

/** Whether the surface shows the session loader: the route waits for the first
 *  plugin scan, or it names a session that has not arrived yet. */
export function routeIsLoading({
  routedSessionId,
  routePendingPluginScan,
  sessions,
  ...view
}: RouteLoadingOptions): boolean {
  const knownHistory = sessionHasHistory(sessions, routedSessionId)

  return (
    routePendingPluginScan ||
    routedSessionIsLoading({ ...view, knownHistory, routedSessionView: Boolean(routedSessionId) })
  )
}

// While a session drag targets one of the surface's EDGES or a tab strip, the
// zone overlay/caret owns the visual — the link overlay stands down.
export function dropOverlayKind(dragKind: DragKind, sessionDragging: boolean, sessionEdgeHover: boolean): DragKind {
  return dragKind === 'files' ? 'files' : sessionDragging && !sessionEdgeHover ? 'session' : null
}

/** An empty composer slot: nothing said, nothing to resume, and not still hydrating. */
export function composerShowsEmpty(messagesEmpty: boolean, routedHasHistory: boolean, loadingSession: boolean): boolean {
  return messagesEmpty && !routedHasHistory && !loadingSession
}

/** A drop target exists only on a mounted, writable composer. */
export function composerAcceptsDrops(showing: boolean, readOnly: boolean): boolean {
  return showing && !readOnly
}

/** Edges and tab strips own the drag visual. Subscribe to the derived booleans, not every
 *  pointer crossing in `$dropHint`: a chat surface renders its whole tile. */
export function useDropOverlayKind(dragKind: DragKind): DragKind {
  const sessionDragging = useStore($sessionTileDragging)
  const sessionEdgeHover = useStore($sessionTileEdgeHover)

  return dropOverlayKind(dragKind, sessionDragging, sessionEdgeHover)
}
