import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TemplatePanel } from './TemplatePanel'
import { ExportDownloads } from './ExportDownloads'
import { queryClient } from '../../lib/queryClient'

function response(status: number, body: unknown = {}, headers: Record<string, string> = {}) {
  return {
    ok: status >= 200 && status < 300, status, json: async () => body, text: async () => JSON.stringify(body),
    blob: async () => new Blob(['x']), headers: new Headers({ 'Content-Type': 'application/json', ...headers }),
  } as unknown as Response
}

const DEFAULTS = {
  organisation: '', reference_scheme: '', page_size: 'A4', margins_mm: { top: 18, right: 16, bottom: 18, left: 16 },
  font_family: 'DejaVu Sans', font_size_pt: 9.5, heading_colour: '#1B1B1B', table_header_colour: '#ECECEC',
  header: '', footer: '', document_order: [], logo: '',
}
const SCHEMA = {
  version: 1, fields: Object.keys(DEFAULTS), defaults: DEFAULTS, page_sizes: ['A4', 'Letter'], fonts: ['DejaVu Sans', 'DejaVu Serif'],
  header_placeholders: ['organisation', 'page'], reference_placeholders: ['index'], min_contrast: 4.5,
  logo: { formats: ['PNG', 'JPEG'], max_upload_bytes: 1000000, max_source_side: 4096, box_mm: [60, 20], available: true },
}
const SHA = 'ab'.repeat(32)
const version = (n: number) => ({
  version: n, template: { ...DEFAULTS, organisation: 'Acme', logo: undefined }, sha256: SHA, set_by: 'owner@example.com', set_at: '2026-12-07T10:00:00', project: 'Board',
})

function renderPanel(isOwner: boolean) {
  return render(
    <QueryClientProvider client={queryClient}>
      <TemplatePanel companyId={3} isOwner={isOwner} documentKeys={['charter', 'c4']} />
    </QueryClientProvider>,
  )
}

describe('documentation export template', () => {
  beforeEach(() => queryClient.clear())
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('shows a Viewer the version in force and its history, without the form', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => response(200, { current: version(2), history: [version(2), version(1)], schema: SCHEMA })))
    renderPanel(false)
    expect(await screen.findByText(/Version 2 in force/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Export template/ }))
    expect(await screen.findByText('Only an Owner changes the template.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Save as a new version' })).not.toBeInTheDocument()
    expect(screen.getByText(/Version 1 · owner@example.com/)).toBeInTheDocument()
  })

  it('saves an Owner\'s template once, sends no digest, and shows the backend\'s refusal', async () => {
    const fetch = vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.method === 'PUT') return response(422, { detail: 'heading_colour #FFFF00 has a contrast of 1.07:1' })
      return response(200, { current: null, history: [], schema: SCHEMA })
    })
    vi.stubGlobal('fetch', fetch)
    renderPanel(true)
    fireEvent.click(await screen.findByRole('button', { name: /Export template/ }))
    fireEvent.change(await screen.findByLabelText(/Organisation/), { target: { value: 'Acme' } })
    fireEvent.change(screen.getByLabelText('Document order'), { target: { value: 'c4\ncharter' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save as a new version' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('heading_colour #FFFF00')
    const puts = fetch.mock.calls.filter(c => c[1]?.method === 'PUT')
    expect(puts).toHaveLength(1)
    const sent = JSON.parse(String(puts[0][1]?.body))
    expect(sent.template.organisation).toBe('Acme')
    expect(sent.template.document_order).toEqual(['c4', 'charter'])
    expect('logo' in sent.template).toBe(false)
    expect('sha256' in sent.template).toBe(false)
  })

  it('pins the download and its manifest to the template version the page shows', async () => {
    const fetch = vi.fn(async (url: string) => String(url).endsWith('/exports')
      ? response(200, { formats: { docx: { available: true, reason: null }, pdf: { available: true, reason: null } } })
      : response(200, {}, { 'Content-Disposition': 'attachment; filename="documentation-pack-5-v1-t2.docx"' }))
    vi.stubGlobal('fetch', fetch)
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    Object.assign(URL, { createObjectURL: vi.fn(() => 'blob:x'), revokeObjectURL: vi.fn() })
    render(<QueryClientProvider client={queryClient}><ExportDownloads packId={5} templateVersion={2} /></QueryClientProvider>)
    fireEvent.click(screen.getByRole('button', { name: 'DOCX' }))
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1))
    fireEvent.click(screen.getByRole('button', { name: 'Signed manifest of the DOCX export' }))
    await waitFor(() => expect(click).toHaveBeenCalledTimes(2))
    const urls = fetch.mock.calls.map(c => String(c[0]))
    expect(urls).toContainEqual(expect.stringContaining('/v1/documentation/5/export/docx?template_version=2'))
    expect(urls).toContainEqual(expect.stringContaining('/v1/documentation/5/export/docx/manifest?template_version=2'))
  })
})
