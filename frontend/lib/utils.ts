import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

/** Merge Tailwind CSS classes safely without style conflicts. */
export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}

/** Return `value` when it is an array, or an empty array for non-array/nullish payloads. */
export function ensureArray<T>(value: T[] | null | undefined): T[];
export function ensureArray<T = unknown>(value: unknown): T[];
export function ensureArray<T>(value: unknown): T[] {
  return Array.isArray(value) ? (value as T[]) : [];
}
