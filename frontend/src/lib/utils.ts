import { clsx, type ClassValue } from "clsx"
import { twMerge } from "tailwind-merge"

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

/** Sens d'écriture : un texte contenant de l'arabe se lit de droite à gauche. */
export const textDirection = (text: string) => (/[\u0600-\u06ff]/.test(text) ? "rtl" : "ltr")
