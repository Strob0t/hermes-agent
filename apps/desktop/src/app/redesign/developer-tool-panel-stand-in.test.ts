// @vitest-environment jsdom
// Own file: Overview read as "shown" while its zone paints it in place of an active tab that can't
// show (HADESK-447). Without this, a plugin reading host.state.overviewOpen saw false while the
// Overview was on screen, and the first toggleOverviewPane() re-showed it instead of a hide.
import { afterEach, expect, it } from 'vitest'

import { group, split } from '@/components/pane-shell/tree/model'
import { $hiddenTreePanes, $layoutTree, isPaneVisible } from '@/components/pane-shell/tree/store'
import { registry } from '@/contrib/registry'
import { closeOverviewPane, openOverviewPane } from '@/store/overview-pane'
import { $shellChoice } from '@/store/shell-variant'

import { $overviewPaneVisible, toggleOverviewPane } from './developer-tool-panel'

afterEach(() => {
  $layoutTree.set(null)
  $hiddenTreePanes.set(new Set())
  $shellChoice.set(null)
  closeOverviewPane()
})

it('reads a stand-in Overview as shown, and one toggle hides it', () => {
  $shellChoice.set(true)
  const stopOverview = registry.register({
    id: 'portal-overview',
    area: 'panes',
    data: { placement: 'right', uncloseable: true },
    render: () => null
  })
  openOverviewPane()
  // The active tab is a tool that is hidden (Files in a chat with no folder): the zone paints Overview.
  $layoutTree.set(
    split('row', [group(['sessions']), group(['workspace']), group(['portal-overview', 'files'], { active: 'files' })])
  )
  $hiddenTreePanes.set(new Set(['files']))

  expect(isPaneVisible('portal-overview')).toBe(false)
  expect($overviewPaneVisible.get()).toBe(true)

  expect(toggleOverviewPane()).toBe(true)
  expect($overviewPaneVisible.get()).toBe(false)

  stopOverview()
})
