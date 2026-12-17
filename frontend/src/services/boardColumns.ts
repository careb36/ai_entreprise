/**
 * Custom board columns, as views only (docs/WORKFLOWS.md §3.5 and §6, slice 4,
 * issue #829; backend `services/loop/board_columns.py`).
 *
 * A column is a label and a position over exactly one of the six task
 * statuses. Placing a card in another column of its own status changes no
 * status and records no task event; a move to another status is the board's
 * status move, as before. Any member reads the columns; a Manager edits them
 * and places cards. Every refusal is the server's.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './api'
import { QUERY_KEYS } from './queryKeys'
import type { BacklogItem, BoardColumnDef } from './api'

export type { BoardColumnDef }

export type ColumnStatus = BacklogItem['status']

export interface CompanyBoardColumns {
  columns: BoardColumnDef[]
  statuses: ColumnStatus[]
  max_columns: number
  label_limit: number
}

export interface Placement {
  id: number
  status: ColumnStatus
  board_column_id: number | null
}

export const boardColumnApi = {
  list: (companyId: number) => api.get<CompanyBoardColumns>(`/v1/companies/${companyId}/board_columns`),
  add: (companyId: number, status: ColumnStatus, label: string) =>
    api.post<BoardColumnDef>(`/v1/companies/${companyId}/board_columns`, { status, label }),
  change: (id: number, change: { label?: string; position?: number }) =>
    api.patch<BoardColumnDef>(`/v1/board_columns/${id}`, change),
  remove: (id: number) => api.delete<{ id: number; cards_returned: number }>(`/v1/board_columns/${id}`),
  place: (taskId: number, columnId: number | null) =>
    api.post<Placement>(`/v1/tasks/${taskId}/board_column`, { board_column_id: columnId }),
}

const listKey = (companyId: number | null) => ['board-columns', companyId] as const

/** The company's columns in board order: any member reads them. */
export function useBoardColumns(companyId: number | null, enabled = true) {
  return useQuery({
    queryKey: listKey(companyId),
    queryFn: () => boardColumnApi.list(companyId as number),
    enabled: enabled && companyId !== null,
  })
}

export type BoardColumnAction =
  | { kind: 'add'; status: ColumnStatus; label: string }
  | { kind: 'rename'; id: number; label: string }
  | { kind: 'move'; id: number; position: number }
  | { kind: 'remove'; id: number }

/** A Manager's change to a column; the backend audits it. Every board reads the columns again. */
export function useBoardColumnAction(companyId: number | null) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (action: BoardColumnAction): Promise<unknown> => {
      switch (action.kind) {
        case 'add': return boardColumnApi.add(companyId as number, action.status, action.label)
        case 'rename': return boardColumnApi.change(action.id, { label: action.label })
        case 'move': return boardColumnApi.change(action.id, { position: action.position })
        case 'remove': return boardColumnApi.remove(action.id)
      }
    },
    onSettled: () => {
      void client.invalidateQueries({ queryKey: listKey(companyId) })
      // Every open board: its columns come with it.
      void client.invalidateQueries({ predicate: query => query.queryKey[0] === 'sprint' && query.queryKey[2] === 'board' })
    },
  })
}

/** Place a card in one of its status's columns (null: the status's own). */
export function usePlaceCard(sprintId: number | null) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ taskId, columnId }: { taskId: number; columnId: number | null }) => boardColumnApi.place(taskId, columnId),
    onSettled: () => { if (sprintId !== null) void client.invalidateQueries({ queryKey: QUERY_KEYS.sprintBoard(sprintId) }) },
  })
}
