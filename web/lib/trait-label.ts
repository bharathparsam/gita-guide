import type { TraitReflection } from "./types";

export function typeLabel(type: TraitReflection["type"]): string {
  return type.charAt(0).toUpperCase() + type.slice(1);
}
