/**
 * A documentation pack exported as DOCX or PDF (issue #694, phase 4):
 * `GET /v1/documentation/{id}/export/{format}` (Viewer) renders the stored
 * pack and sends it as an attachment; `.../manifest` sends the export's signed
 * manifest, which lists the file's sha256 beside the pack's Markdown.
 * `GET /v1/documentation/exports` says which formats this deployment can
 * render (WeasyPrint needs native libraries) and why one cannot. A
 * `templateVersion` pins both the file and its manifest to one version of the
 * company's template (`?template_version=`, `0` for none), so the manifest
 * signs the very bytes downloaded beside it.
 */
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from './api'
import { fetchBlob } from './api/client'

export const EXPORT_FORMATS = ['docx', 'pdf'] as const
export type ExportFormat = typeof EXPORT_FORMATS[number]

export interface ExportFormats {
  formats: Record<ExportFormat, { available: boolean; reason: string | null }>
}

const pinned = (templateVersion?: number) => templateVersion === undefined ? '' : `?template_version=${templateVersion}`

export const packExportApi = {
  formats: () => api.get<ExportFormats>('/v1/documentation/exports'),
  download: (packId: number, format: ExportFormat, templateVersion?: number) =>
    fetchBlob(`/v1/documentation/${packId}/export/${format}${pinned(templateVersion)}`),
  manifest: (packId: number, format: ExportFormat, templateVersion?: number) =>
    fetchBlob(`/v1/documentation/${packId}/export/${format}/manifest${pinned(templateVersion)}`),
}

export function useExportFormats() {
  return useQuery({ queryKey: ['documentation-export-formats'], queryFn: packExportApi.formats, staleTime: 5 * 60_000 })
}

export function useDownloadExport() {
  return useMutation({
    mutationFn: ({ packId, format, manifest, templateVersion }: { packId: number; format: ExportFormat; manifest?: boolean; templateVersion?: number }) =>
      manifest ? packExportApi.manifest(packId, format, templateVersion) : packExportApi.download(packId, format, templateVersion),
  })
}
