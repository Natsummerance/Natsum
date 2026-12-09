import type { ModelSelection } from "@gloom/shared";
import type { IModelSelectionService } from "@gloom/services";
/** 在 Automation Select 转为一次 Submission 的边界固定模型身份。 */
export declare function resolveAutomationSubmissionModelSelection(params: {
    selection?: ModelSelection;
    fixedSelection?: ModelSelection;
    readSelection?: () => Promise<ModelSelection | undefined>;
    modelSelectionService: Pick<IModelSelectionService, "getView">;
}): Promise<ModelSelection>;
//# sourceMappingURL=automationModelSelection.d.ts.map