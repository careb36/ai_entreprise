import type { Key, ReactNode } from 'react'

export interface TableColumn<Row> {
  key: string
  header: ReactNode
  /** The cell; without it the row's own value at `key` is shown. */
  cell?: (row: Row) => ReactNode
  /** Figures: right-aligned in tabular numerals, as Carbon's data table aligns them. */
  numeric?: boolean
  /** Hidden from view but read to a screen reader (an actions column). */
  headerHidden?: boolean
  className?: string
}

const DENSITY = { compact: 'px-3 py-1.5', default: 'px-3 py-2.5' } as const

/**
 * A data table after IBM Carbon's: a caption read to a screen reader, an
 * optional sticky header, two densities, numeric columns aligned right, one
 * divider between rows and the empty state inside the table's frame. A row
 * opens something through its own link (Carbon keeps row actions in the row). Columns
 * are data, so every table on every page lines up the same way.
 */
export function Table<Row>({
  columns, rows, rowKey, caption, empty, density = 'default', stickyHeader = false, className = '',
}: {
  columns: TableColumn<Row>[]
  rows: Row[]
  rowKey: (row: Row, index: number) => Key
  /** What the table lists, for a screen reader (visually hidden). */
  caption: string
  /** Shown in place of the rows when there are none (an `EmptyState`, a sentence). */
  empty?: ReactNode
  density?: keyof typeof DENSITY
  stickyHeader?: boolean
  className?: string
}) {
  const pad = DENSITY[density]
  const align = (column: TableColumn<Row>) => column.numeric ? 'text-right tabular-nums' : 'text-left'
  return (
    <div className={`overflow-x-auto ${className}`}>
      <table className="w-full border-collapse text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead className={stickyHeader ? 'sticky top-0 z-10 bg-canvas-subtle' : 'bg-canvas-subtle'}>
          <tr>
            {columns.map(column => (
              <th key={column.key} scope="col"
                className={`${pad} ${align(column)} whitespace-nowrap border-b border-border text-xs font-medium text-fg-muted ${column.className ?? ''}`}>
                {column.headerHidden ? <span className="sr-only">{column.header}</span> : column.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 ? (
            <tr>
              <td colSpan={columns.length} className="px-3 py-6 text-center text-sm text-fg-muted">{empty}</td>
            </tr>
          ) : rows.map((row, index) => (
            <tr key={rowKey(row, index)} className="border-b border-border last:border-b-0 hover:bg-surface-hover/50">
              {columns.map(column => (
                <td key={column.key} className={`${pad} ${align(column)} align-middle text-fg ${column.className ?? ''}`}>
                  {column.cell ? column.cell(row) : String((row as Record<string, unknown>)[column.key] ?? '')}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
