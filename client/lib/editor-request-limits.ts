/** Must match the editor API's bounded request contract. */
export const MAX_COMMIT_OPERATIONS = 1_000;
export const MAX_PREVIEW_OPERATIONS = 10_000;
export const MAX_COMMIT_BODY_BYTES = 8 * 1024 * 1024;
export const MAX_PREVIEW_BODY_BYTES = 32 * 1024 * 1024;
export const COMMIT_ENVELOPE_BYTES = 512;
