// Matching a voice name a person typed to the names an engine lists (ADR-065).
//
// A card saved long ago can hold `Goldfinch` while the engine lists `goldfinch`.
// Those are the same voice — the engine writes its own names, and a field is not
// the authority on them. So a dropdown shows the row the field refers to even when
// the spelling differs, and the page offers one press to take the engine's spelling
// into the field. It never rewrites the field on its own: what a person typed stays
// exactly as typed until they press something or save.

export type VoiceRow = { id: string }

/** The name's own comparison: surrounding blanks and letter case are not part of it. */
export const sameVoiceName = (a: string, b: string): boolean =>
  a.trim().toLowerCase() === b.trim().toLowerCase()

/**
 * The row a field's text refers to, by id, or null when it names nothing the list
 * offers. A blank field names nothing either, which is the honest "no name set".
 */
export const voiceChoice = (rows: VoiceRow[], typed: string): string | null => {
  const want = (typed ?? '').trim()
  if (!want) return null
  return rows.find((r) => sameVoiceName(r.id, want))?.id ?? null
}
