import { useState } from 'react'

import { StatusPendingIcon } from '@/components/chat/status-pending-icon'
import { StatusRow } from '@/components/chat/status-row'
import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import { DisclosureCaret } from '@/components/ui/disclosure-caret'
import { Tip } from '@/components/ui/tooltip'
import { useI18n } from '@/i18n'
import type { SessionControlSubgoalItem } from '@/store/session-control'

interface CriterionActionsProps {
  index: number
  isBusy: boolean
  onCopy: () => void
  onRemove: () => void
}

export function CriterionActions({ index, isBusy, onCopy, onRemove }: CriterionActionsProps) {
  const ctrl = useI18n().t.statusStack.control

  return (
    <div className="flex shrink-0 items-center gap-0.5">
      <Tip label={ctrl.copyCriterion(index)}>
        <Button
          aria-label={ctrl.copyCriterion(index)}
          className="size-6 rounded text-muted-foreground/60 hover:text-foreground/90"
          onClick={onCopy}
          size="icon-xs"
          type="button"
          variant="ghost"
        >
          <Codicon name="copy" size="0.7rem" />
        </Button>
      </Tip>
      <Button
        aria-label={ctrl.removeCriterion(index)}
        className="size-6 rounded text-muted-foreground/60 hover:text-destructive"
        disabled={isBusy}
        onClick={onRemove}
        size="icon-xs"
        type="button"
        variant="ghost"
      >
        <Codicon name="close" size="0.7rem" />
      </Button>
    </div>
  )
}

interface GoalCriteriaGroupsProps {
  isBusy: boolean
  items: SessionControlSubgoalItem[]
  onCopy: (text: string) => void
  onRemove: (index: number) => void
}

interface IndexedItem {
  index: number
  item: SessionControlSubgoalItem
}

function CriterionDetail({ item }: { item: SessionControlSubgoalItem }) {
  const ctrl = useI18n().t.statusStack.control
  const decision = item.decision

  return (
    <div className="mb-1 mt-0.5 space-y-1 rounded-md border border-(--ui-stroke-tertiary)/60 px-2 py-1.5 text-[0.7rem] leading-4 text-foreground/80">
      {item.check && (
        <div>
          <div className="text-[0.62rem] font-semibold uppercase tracking-wide text-muted-foreground/75">
            {ctrl.criteriaCheck}
          </div>
          <div className="break-words">{item.check}</div>
        </div>
      )}
      {decision && (
        <div>
          <div className="text-[0.62rem] font-semibold uppercase tracking-wide text-muted-foreground/75">
            {ctrl.criteriaDecision}
          </div>
          {decision.question && <div className="break-words">{decision.question}</div>}
          {decision.options && decision.options.length > 0 && (
            <ul className="mt-0.5 space-y-0.5">
              {decision.options.map(option => (
                <li className="break-words text-foreground/85" key={option}>
                  {option}
                </li>
              ))}
            </ul>
          )}
          {decision.recommendation && (
            <div className="mt-0.5">
              <span className="text-muted-foreground/75">{ctrl.criteriaRecommendation}</span>{' '}
              <span data-slot="goal-recommendation">{decision.recommendation}</span>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function itemGlyph(status: SessionControlSubgoalItem['status']) {
  if (status === 'done') {
    return <Codicon aria-hidden className="text-ds-success/80" name="pass-filled" size="0.7rem" />
  }

  if (status === 'owner' || status === 'blocked') {
    return <Codicon aria-hidden className="text-ds-warning" name="account" size="0.7rem" />
  }

  if (status === 'waiting') {
    return <Codicon aria-hidden className="text-muted-foreground/75" name="watch" size="0.7rem" />
  }

  return <StatusPendingIcon />
}

export function GoalCriteriaGroups({ isBusy, items, onCopy, onRemove }: GoalCriteriaGroupsProps) {
  const ctrl = useI18n().t.statusStack.control
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set())
  const [doneOpen, setDoneOpen] = useState(false)

  const indexed: IndexedItem[] = items.map((item, idx) => ({ index: idx + 1, item }))

  const groups = [
    {
      key: 'owner',
      label: ctrl.criteriaGroupOwner,
      rows: indexed.filter(({ item }) => item.status === 'owner' || item.status === 'blocked')
    },
    {
      key: 'open',
      label: ctrl.criteriaGroupOpen,
      rows: indexed.filter(({ item }) => item.status === 'open' || item.status === 'waiting')
    },
    { key: 'done', label: ctrl.criteriaGroupDone, rows: indexed.filter(({ item }) => item.status === 'done') }
  ].filter(group => group.rows.length > 0)

  const toggle = (id: string) =>
    setExpanded(prev => {
      const next = new Set(prev)

      if (!next.delete(id)) {
        next.add(id)
      }

      return next
    })

  return (
    <div>
      {groups.map(group => {
        const collapsible = group.key === 'done'
        const open = !collapsible || doneOpen

        return (
          <div key={group.key}>
            <StatusRow
              className="text-[0.68rem] font-medium text-muted-foreground/75"
              depth={1}
              expanded={collapsible ? open : undefined}
              leading={collapsible ? <DisclosureCaret open={open} /> : undefined}
              onActivate={collapsible ? () => setDoneOpen(value => !value) : undefined}
            >
              <span>{`${group.label} · ${group.rows.length}`}</span>
            </StatusRow>
            {open &&
              group.rows.map(({ index, item }) => {
                const plain = item.id === ''
                const isOpen = !plain && expanded.has(item.id)

                return (
                  <div key={`${index}-${item.id}-${item.text}`}>
                    <StatusRow
                      className="text-xs leading-4 text-foreground/85"
                      depth={1}
                      expanded={plain ? undefined : isOpen}
                      leading={itemGlyph(item.status)}
                      onActivate={plain ? undefined : () => toggle(item.id)}
                      trailing={
                        plain ? (
                          <CriterionActions
                            index={index}
                            isBusy={isBusy}
                            onCopy={() => onCopy(item.text)}
                            onRemove={() => onRemove(index)}
                          />
                        ) : undefined
                      }
                    >
                      <span className="sr-only">{index}.</span>
                      {!plain && (
                        <span className="mr-1.5 font-mono text-[0.68rem] text-muted-foreground/75">{item.id}</span>
                      )}
                      <span className={item.status === 'done' ? 'break-words text-muted-foreground' : 'break-words'}>
                        {item.text}
                      </span>
                      {item.status === 'waiting' && (
                        <span className="shrink-0 text-[0.68rem] text-muted-foreground/75" data-slot="goal-waiting">
                          {ctrl.criteriaWaiting}
                        </span>
                      )}
                    </StatusRow>
                    {isOpen && (
                      <div className="pl-7 pr-2">
                        <CriterionDetail item={item} />
                      </div>
                    )}
                  </div>
                )
              })}
          </div>
        )
      })}
    </div>
  )
}

interface GoalCriteriaListProps {
  isBusy: boolean
  items?: SessionControlSubgoalItem[]
  onCopy: (text: string) => void
  onRemove: (index: number) => void
  subgoals: string[]
}

export function GoalCriteriaList({ isBusy, items, onCopy, onRemove, subgoals }: GoalCriteriaListProps) {
  if (items) {
    return <GoalCriteriaGroups isBusy={isBusy} items={items} onCopy={onCopy} onRemove={onRemove} />
  }

  if (subgoals.length === 0) {
    return null
  }

  return (
    <div>
      {subgoals.map((subgoal, idx) => {
        const index = idx + 1

        return (
          <StatusRow
            className="text-xs leading-4 text-foreground/85"
            depth={1}
            key={`${index}-${subgoal}`}
            leading={<StatusPendingIcon />}
            trailing={
              <CriterionActions
                index={index}
                isBusy={isBusy}
                onCopy={() => onCopy(subgoal)}
                onRemove={() => onRemove(index)}
              />
            }
          >
            <span className="sr-only">{index}.</span>
            <span className="break-words">{subgoal}</span>
          </StatusRow>
        )
      })}
    </div>
  )
}

interface GoalCriteriaHeaderProps {
  count: number
  isBusy: boolean
  onAdd: () => void
  onClear: () => void
}

export function GoalCriteriaHeader({ count, isBusy, onAdd, onClear }: GoalCriteriaHeaderProps) {
  const ctrl = useI18n().t.statusStack.control

  return (
    <StatusRow
      className="text-[0.68rem] font-medium text-muted-foreground/75"
      leading={
        <span
          aria-hidden="true"
          className="inline-flex text-muted-foreground/70"
          data-slot="criteria-state-marker"
        >
          <Codicon name="checklist" size="0.8rem" />
        </span>
      }
      trailing={
        <div className="flex items-center gap-1">
          <Button
            className="text-[0.68rem] text-muted-foreground/75 hover:text-foreground/90"
            disabled={isBusy}
            onClick={onAdd}
            size="micro"
            type="button"
            variant="text"
          >
            {ctrl.addCriterion}
          </Button>
          {count > 0 && (
            <Button
              className="text-[0.68rem] text-muted-foreground/60 hover:text-destructive"
              disabled={isBusy}
              onClick={onClear}
              size="micro"
              type="button"
              variant="text"
            >
              {ctrl.clearCriteria}
            </Button>
          )}
        </div>
      }
      trailingVisible
    >
      {ctrl.criteriaHeader(count)}
    </StatusRow>
  )
}
