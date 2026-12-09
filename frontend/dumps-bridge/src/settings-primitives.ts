// Re-export the original implementations, preserving other bridge surfaces.
export * from './trajectory-primitives.ts'
export { Button } from '../../references/dumps/packages/client/ui-primitives/src/client/Button.tsx'
export { Tag } from '../../references/dumps/packages/client/ui-primitives/src/client/Tag.tsx'
export { SettingsForm } from '../../references/dumps/packages/client/ui-primitives/src/client/settings-form/SettingsForm.tsx'
export { SettingsSecretField, SettingsValueField } from '../../references/dumps/packages/client/ui-primitives/src/client/settings-form/fields.tsx'
export { SettingsFormModel, settingsNumberField, settingsTextField } from '../../references/dumps/packages/client/ui-primitives/src/client/settings-form/form-model.ts'
export type { SettingsFieldState, SettingsFormActions, SettingsFormPathOp, SettingsFormScope, SettingsFormScopeSnapshot, SettingsFormShell } from '../../references/dumps/packages/client/ui-primitives/src/client/settings-form/form-model.ts'
export { useDismissOnOutsidePointer } from '../../references/dumps/packages/client/ui-primitives/src/client/useDismissOnOutsidePointer.ts'
