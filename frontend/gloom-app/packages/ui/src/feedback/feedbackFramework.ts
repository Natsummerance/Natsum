import {
  DEFAULT_FEEDBACK_TICKET_FRAMEWORK,
  type GloomProvider,
  type FeedbackTicketFramework,
} from "@gloom/shared";

export function inferFeedbackFrameworkFromAgentProvider(
  _provider: GloomProvider | null | undefined,
): FeedbackTicketFramework {
  return DEFAULT_FEEDBACK_TICKET_FRAMEWORK;
}
