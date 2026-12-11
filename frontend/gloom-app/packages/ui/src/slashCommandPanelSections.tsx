import { useMemo } from "react";
import { isAppSlashCommandSuggestion } from "@/slashCommandHelpers.js";
import type { IntlInstance } from "@/i18n/IntlProvider.js";
import type { PromptInputSuggestionItem } from "@/lib/promptInputTriggers.js";
import {
  type MentionPanelOption,
  type MentionPanelSection,
} from "@/mentions/components/MentionPanel.js";

/**
 * 内核目录里内置命令的描述只有英文；这里按命令值挂本地化面，
 * 目录缺失键或非内置命令一律回退目录原文（与原生 ui-commands 的 HOST_FACES 同语义）。
 */
const BUILTIN_COMMAND_DESCRIPTION_KEYS: Readonly<Record<string, string>> = {
  goal: "chat.slash.builtin.goal.description",
  feedback: "chat.slash.builtin.feedback.description",
  compact: "chat.slash.builtin.compact.description",
  permission: "chat.slash.builtin.permission.description",
  export: "chat.slash.builtin.export.description",
  model: "chat.slash.builtin.model.description",
};

function builtinCommandDescription(
  suggestion: PromptInputSuggestionItem,
  intl: IntlInstance,
): string {
  const key = BUILTIN_COMMAND_DESCRIPTION_KEYS[suggestion.value];
  if (key === undefined) {
    return suggestion.description;
  }
  try {
    return intl.formatMessage({ id: key });
  } catch {
    return suggestion.description;
  }
}

export function useSlashCommandMentionPanelSections(
  intl: IntlInstance,
  commandsLength: number,
  filteredCommandSuggestions: PromptInputSuggestionItem[],
  filteredSkillSuggestions: PromptInputSuggestionItem[],
  skillsLoading: boolean,
  skillsError: string | null,
  filteredSubagentSuggestions: PromptInputSuggestionItem[],
  subagentsLoading: boolean,
  subagentsError: string | null,
): MentionPanelSection[] {
  return useMemo(
    () => [
      {
        id: "commands",
        title: intl.formatMessage({ id: "chat.slash.commands.title" }),
        options: filteredCommandSuggestions.map<MentionPanelOption>((suggestion) => {
          const description = isAppSlashCommandSuggestion(suggestion)
            ? suggestion.description
            : builtinCommandDescription(suggestion, intl);
          return {
            id: suggestion.id,
            // 修复原因：7c20a02c71（无关的浏览器资源修复）误删了 App 操作的本地化名称，计划模式
            // 退回显示 `/plan`，违反 docs/plan-slash-command.md；App 操作按其 label 展示。
            label: isAppSlashCommandSuggestion(suggestion)
              ? suggestion.label
              : `/${suggestion.value}`,
            description,
            content: (
              <span className="min-w-0 flex-1 flex items-center gap-2">
                <span className="truncate text-ui-base font-medium text-foreground max-w-[40%]">
                  {isAppSlashCommandSuggestion(suggestion)
                    ? suggestion.label
                    : `/${suggestion.value}`}
                </span>
                <span className="truncate text-ui-base text-foreground-subtlest flex-1">
                  {description}
                </span>
              </span>
            ),
          };
        }),
        loading: false,
        emptyText:
          commandsLength === 0
            ? intl.formatMessage({ id: "chat.slash.emptyUnavailable" })
            : intl.formatMessage({ id: "chat.slash.emptyResults" }),
      },
      {
        id: "skills",
        title: intl.formatMessage({ id: "chat.slash.skills.title" }),
        options: filteredSkillSuggestions.map<MentionPanelOption>((suggestion) => ({
          id: suggestion.id,
          label: `$${suggestion.value}`,
          description: suggestion.description,
          content: (
            <span className="min-w-0 flex-1 flex items-center gap-2">
              <span className="truncate text-ui-base font-medium text-foreground max-w-[40%]">
                {`$${suggestion.value}`}
              </span>
              <span className="truncate text-ui-base text-foreground-subtlest flex-1">
                {suggestion.description}
              </span>
            </span>
          ),
        })),
        loading: skillsLoading,
        loadingText: intl.formatMessage({ id: "chat.mention.category.loading" }),
        emptyText: intl.formatMessage({ id: "chat.slash.skills.empty" }),
        errorText: skillsError,
      },
      {
        id: "subagents",
        title: intl.formatMessage({ id: "chat.slash.subagents.title" }),
        options: filteredSubagentSuggestions.map<MentionPanelOption>((suggestion) => ({
          id: suggestion.id,
          label: suggestion.value,
          description: suggestion.description,
          content: (
            <span className="min-w-0 flex-1 flex items-center gap-2">
              <span className="truncate text-ui-base font-medium text-foreground max-w-[40%]">
                {suggestion.value}
              </span>
              <span className="truncate text-ui-base text-foreground-subtlest flex-1">
                {suggestion.description}
              </span>
            </span>
          ),
        })),
        loading: subagentsLoading,
        emptyText: intl.formatMessage({ id: "chat.slash.subagents.empty" }),
        errorText: subagentsError,
      },
    ],
    [
      commandsLength,
      filteredCommandSuggestions,
      filteredSkillSuggestions,
      filteredSubagentSuggestions,
      intl,
      skillsError,
      skillsLoading,
      subagentsError,
      subagentsLoading,
    ],
  );
}
