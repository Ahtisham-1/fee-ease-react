import type { Parent, UpdateParentData } from "../types";
import {
  buildQueryString,
  fetchAllPages,
  type PaginatedResponse,
  requestJson,
  unwrapPaginated,
} from "./apiClient";

interface BackendParent {
  id: number;
  name: string;
  phone: string;
}

export interface NewParentData {
  name: string;
  phone: string;
}

export interface ParentQueryParams {
  page?: number;
  limit?: number;
  search?: string;
}

function mapParent(p: BackendParent): Parent {
  return { id: String(p.id), name: p.name, phone: p.phone };
}

export async function getParentsPage(
  params?: ParentQueryParams,
): Promise<PaginatedResponse<Parent>> {
  const qs = buildQueryString(params ? { ...params } : undefined);
  const raw = await requestJson<PaginatedResponse<BackendParent> | BackendParent[]>(
    `/api/parents/${qs}`,
  );
  const page = unwrapPaginated<BackendParent>(raw, "parents");
  return { ...page, data: page.data.map(mapParent) };
}

export async function getParents(params?: ParentQueryParams): Promise<Parent[]> {
  if (params && (params.page !== undefined || params.limit !== undefined || params.search)) {
    const page = await getParentsPage(params);
    return page.data;
  }
  const rows = await fetchAllPages<BackendParent>(
    (page, limit) => `/api/parents/${buildQueryString({ page, limit })}`,
    "parents",
  );
  return rows.map(mapParent);
}

export async function createParent(data: NewParentData): Promise<Parent> {
  const saved = await requestJson<BackendParent>("/api/parents/", {
    method: "POST",
    body: { name: data.name, phone: data.phone },
  });
  return mapParent(saved);
}

export async function updateParent(
  parentId: string,
  data: UpdateParentData,
): Promise<Parent> {
  const saved = await requestJson<BackendParent>(`/api/parents/${parentId}`, {
    method: "PATCH",
    body: { name: data.name, phone: data.phone },
  });
  return mapParent(saved);
}

export async function deleteParent(parentId: string): Promise<void> {
  await requestJson<{ Ok: boolean }>(`/api/parents/${parentId}`, {
    method: "DELETE",
  });
}
