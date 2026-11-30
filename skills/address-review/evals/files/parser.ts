import type { Request } from "./fixtures/request.schema";

export function parseRecords(request: Request): string[] {
  return request.records.map((record) => record.id);
}
