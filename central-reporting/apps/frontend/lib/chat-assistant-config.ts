import type { AppAssistant, AppPrompt } from "./api";

/** Onboarding is paused in the UI; keep only app/capability starter prompts.
 * Stored persona data and backend contracts are deliberately left intact.
 */
export function getChatAssistantConfig(
  configured: AppAssistant[],
  requestedId: string | null,
  fallbackPrompts: AppPrompt[],
) {
  const assistants = configured.filter((assistant) => assistant.id !== "onboarding");
  const activeAssistant = assistants.find((assistant) => assistant.id === requestedId) ?? assistants[0];
  const prompts = activeAssistant?.prompts?.length ? activeAssistant.prompts : fallbackPrompts;
  return { assistants, activeAssistant, startPrompts: prompts.slice(0, 6) };
}
