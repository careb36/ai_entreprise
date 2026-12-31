/**
 * A company's documentation template (issue #694): how the DOCX and PDF
 * exports look, never what a document says. `GET .../documentation/template`
 * (Viewer) gives the version in force, the recent versions and what a
 * template may set; `PUT` (Owner) saves the next version, or turns templates
 * off with `null`. The backend checks the template against its closed schema
 * (a refusal is a 422 naming the field) and computes its sha256; nothing here
 * sends a digest. A logo is uploaded first (`POST .../template/logo`, Owner):
 * the backend re-encodes the image and answers the sha256 it computed, which
 * the template then names in `logo`.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, fetchApi } from './api'
import { fetchBlob } from './api/client'

export interface Margins { top: number; right: number; bottom: number; left: number }

export interface DocTemplate {
  organisation: string
  reference_scheme: string
  page_size: string
  margins_mm: Margins
  font_family: string
  font_size_pt: number
  heading_colour: string
  table_header_colour: string
  header: string
  footer: string
  document_order: string[]
  /** The sha256 of an uploaded logo; absent or empty for none. */
  logo?: string
}

export interface TemplateVersion {
  version: number
  template: DocTemplate | null
  sha256: string
  set_by: string
  set_at: string | null
  project: string
}

export interface TemplateSchema {
  version: number
  fields: string[]
  defaults: DocTemplate
  page_sizes: string[]
  fonts: string[]
  header_placeholders: string[]
  reference_placeholders: string[]
  min_contrast: number
  logo: { formats: string[]; max_upload_bytes: number; max_source_side: number; box_mm: number[]; available: boolean }
}

export interface TemplateState {
  current: TemplateVersion | null
  /** Names the template in force: a save says which it was made from. */
  edit_tag?: string
  history: TemplateVersion[]
  schema: TemplateSchema
}

export interface UploadedLogo {
  sha256: string
  width: number
  height: number
  bytes: number
}

const base = (companyId: number) => `/v1/companies/${companyId}/documentation/template`

export const documentationTemplateApi = {
  get: (companyId: number) => api.get<TemplateState>(base(companyId)),
  /** Each save is a new audited version: sent once, never resent. */
  save: (companyId: number, template: DocTemplate | null, madeFrom?: string) =>
    fetchApi<TemplateState>(base(companyId), { method: 'PUT', body: JSON.stringify({ template, made_from: madeFrom }), once: true }),
  uploadLogo: (companyId: number, imageBase64: string) =>
    fetchApi<UploadedLogo>(`${base(companyId)}/logo`, { method: 'POST', body: JSON.stringify({ image_base64: imageBase64 }), once: true }),
  logo: (companyId: number, sha256: string) => fetchBlob(`${base(companyId)}/logo/${sha256}`),
}

export const documentationTemplateKey = (companyId: number) => ['documentation-template', companyId] as const

export function useDocumentationTemplate(companyId: number | null | undefined) {
  return useQuery({
    queryKey: documentationTemplateKey(companyId ?? 0),
    queryFn: () => documentationTemplateApi.get(companyId as number),
    enabled: typeof companyId === 'number',
  })
}

export function useSaveDocumentationTemplate(companyId: number) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ template, madeFrom }: { template: DocTemplate | null; madeFrom?: string }) => documentationTemplateApi.save(companyId, template, madeFrom),
    onSuccess: state => client.setQueryData(documentationTemplateKey(companyId), state),
  })
}

export function useUploadDocumentationLogo(companyId: number) {
  return useMutation({ mutationFn: (imageBase64: string) => documentationTemplateApi.uploadLogo(companyId, imageBase64) })
}

/** The stored logo as an object URL for a preview; null while none. */
export function useDocumentationLogo(companyId: number, sha256: string | undefined) {
  return useQuery({
    queryKey: ['documentation-logo', companyId, sha256],
    queryFn: async () => URL.createObjectURL((await documentationTemplateApi.logo(companyId, sha256 as string)).blob),
    enabled: Boolean(sha256),
    staleTime: Infinity,
  })
}
