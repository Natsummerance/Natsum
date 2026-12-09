import {
  GLOOM_AGENT_PROVIDER,
  GLOOM_COMMAND_AGENT_SOURCES,
  type GloomProvider,
  type CommandAgentSource,
} from "@gloom/shared";

export const COMMAND_AGENT_SOURCES = [
  ...GLOOM_COMMAND_AGENT_SOURCES,
] as const satisfies readonly CommandAgentSource[];

export const COMMAND_AGENT_SOURCE_META: Record<
  CommandAgentSource,
  {
    labelId: string;
    provider: GloomProvider;
    pathHint: string;
  }
> = {
  gloomAgent: {
    labelId: "settings.commands.source.gloomAgent",
    pathHint: "~/.gloom/commands",
    provider: GLOOM_AGENT_PROVIDER,
  },
};
