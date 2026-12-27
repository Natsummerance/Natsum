import { type Concept, type StructureDoc } from "@/data/protocolDocs.js";

export function normalizeText(value: string) {
  return value.toLowerCase().trim();
}

export function matchesStructure(structure: StructureDoc, query: string) {
  if (!query) return true;
  const haystack = [
    structure.title,
    structure.path,
    structure.purpose,
    structure.oldShape ?? "",
    structure.newShape,
    structure.migration,
    ...structure.fields.flatMap((field) => [
      field.name,
      field.type,
      field.meaning,
      field.owner,
      field.oldName ?? "",
      field.notes ?? "",
    ]),
  ]
    .join(" ")
    .toLowerCase();
  return haystack.includes(query);
}

export function matchesConcept(concept: Concept, query: string) {
  if (!query) return true;
  return [
    concept.name,
    concept.summary,
    concept.lifecycle,
    concept.owner,
    concept.source,
    ...(concept.aliases ?? []),
  ]
    .join(" ")
    .toLowerCase()
    .includes(query);
}
