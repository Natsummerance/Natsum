/* eslint-disable max-lines -- 账号管理三分栏（余额/套餐/API Keys）与同源站点信封、登录态契约
   集中在本文件：设置页按分栏整体注册组件，拆分会把同一条 /api 传输与 401 引导散到多个文件。 */
// 账号管理设置分栏（task-6）：Deeksuck 余额与套餐从使用统计脱离至此。
// 数据走现有同源站点接口：POST <base>natsum-files/v1/natsum/site，body {path, method, body}，
// 与 deeksuck/modules/api.js 同一信封；未登录时后端 local_usage.site_usage 回退本地台账，
// 套餐接口 /api/recharge 未登录返回 401，这里统一引导登录。
// 分栏内「余额｜套餐」切换复用原生 usage-stats 药丸样式，指标卡复用 UsageMetricCard。
import { useCallback, useContext, useEffect, useRef, useState } from "react";
import {
  Coins,
  Copy,
  Gift,
  LoaderCircle,
  Plus,
  RefreshCw,
  TriangleAlertIcon,
  Wallet,
} from "lucide-react";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog.js";
import { Alert, AlertDescription } from "@/components/ui/alert.js";
import { Button } from "@/components/ui/button.js";
import { Checkbox } from "@/components/ui/checkbox.js";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog.js";
import { Input } from "@/components/ui/input.js";
import { Label } from "@/components/ui/label.js";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select.js";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs.js";
import { toast } from "@/components/ui/toast.js";
import { NatsumIntegration } from "@/NatsumIntegration.js";
import { useGloomIntl } from "@/i18n/IntlProvider.js";
import { setPendingSettingsSectionIntent } from "@/lib/settingsNavigation.js";
import {
  USAGE_STATS_TABS_LIST_CLASS,
  USAGE_STATS_TABS_TRIGGER_CLASS,
  UsageEmptyState,
  UsageMetricCard,
  formatCompactNumber,
} from "@/settings/usage-stats/usageStatsUiParts.js";

type AccountTab = "balance" | "billing" | "keys";
type IntlLike = ReturnType<typeof useGloomIntl>["intl"];

type Credits = {
  balance?: number | null;
  total_spent?: number | null;
  gift_balance?: number | null;
  reserved?: number;
  updated_at?: number;
};
type OverviewValue = { credits?: Credits; api_base_url?: string };
type RechargePlan = {
  id: string;
  name: string;
  amount_fen: number;
  credits: number;
  storage_gib: number;
  persona_limit: number | null;
};
type RechargeOrder = {
  id: string;
  name: string;
  order_code: string;
  amount_fen: number;
  credits: number;
  status: string;
  created_at: number;
  week_start?: string;
  plan?: string;
};
export type RechargeValue = {
  enabled: boolean;
  week_start: string;
  tier_label?: string;
  plans: RechargePlan[];
  orders: RechargeOrder[];
};

class SiteError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
  }
}

type SiteWindow = Window & { __NATSUM_BASE_PATH__?: string };

// 同源站点接口传输：POST 信封 {path, method, body}，响应 {value} 或 {error:{message}}。
async function siteCall<T>(
  path: string,
  options: { method?: string; body?: object; signal?: AbortSignal } = {},
): Promise<T> {
  const base = typeof window === "undefined" ? undefined : (window as SiteWindow).__NATSUM_BASE_PATH__;
  const prefix =
    typeof base === "string" && /^\/(?:[A-Za-z0-9_-]+\/)*$/.test(base) ? base : "/";
  const response = await fetch(prefix + "natsum-files/v1/natsum/site", {
    method: "POST",
    cache: "no-store",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-Natsum-Intent": "1" },
    body: JSON.stringify({
      path,
      method: options.method ?? "GET",
      ...(options.body !== undefined ? { body: options.body } : {}),
    }),
    signal: options.signal,
  });
  let envelope: { value?: T; error?: { message?: string } } | null = null;
  try {
    envelope = (await response.json()) as { value?: T; error?: { message?: string } };
  } catch {
    envelope = null;
  }
  if (!response.ok) {
    throw new SiteError(response.status, envelope?.error?.message ?? "Deeksuck 请求失败");
  }
  return envelope?.value as T;
}

const money = (fen: number) => `¥${(fen / 100).toFixed(2)}`;

// 充值订单状态文案键；未知状态直接展示原值，不伪造中文。
const ORDER_STATUS_KEYS: Record<string, string> = {
  pending: "settings.account.orderStatus.pending",
  submitted: "settings.account.orderStatus.submitted",
  settling: "settings.account.orderStatus.settling",
  credited: "settings.account.orderStatus.credited",
};

function openAccountDialog() {
  window.dispatchEvent(new Event("natsum:open-account"));
}

// 订单状态文案：已知状态走 i18n 键，未知状态直接展示原值。
function orderStatusLabel(intl: IntlLike, status: string): string {
  const key = ORDER_STATUS_KEYS[status];
  return key ? intl.formatMessage({ id: key }) : status;
}

type ApiKeyRow = {
  id: number | string;
  name?: string;
  masked_key?: string;
  status?: string;
  quota?: number | null;
  used_credits?: number | null;
  models?: string[];
  created_at?: number;
  expires_at?: number;
  persona?: { id: number | string; name?: string } | null;
};
type KeysValue = { items?: ApiKeyRow[] };
type PersonaRow = { id: number | string; name?: string };
type ModelRow = { model_id?: string; id?: string };

// 站点 Key 状态 → i18n 键；revoked 归入 disabled 文案，未知状态展示原值。
const KEY_STATUS_KEYS: Record<string, string> = {
  enabled: "settings.account.keyStatus.enabled",
  disabled: "settings.account.keyStatus.disabled",
  expired: "settings.account.keyStatus.expired",
  exhausted: "settings.account.keyStatus.exhausted",
  revoked: "settings.account.keyStatus.disabled",
};
function keyStatusLabel(intl: IntlLike, status?: string): string {
  const key = status ? KEY_STATUS_KEYS[status] : undefined;
  return key ? intl.formatMessage({ id: key }) : status ?? "—";
}

// Select 的「不加载角色」哨兵值：原生 Select 不接受空字符串 value。
const NO_PERSONA = "__none";

function KeysPanel({ intl, locale }: { intl: IntlLike; locale: string }) {
  const [keys, setKeys] = useState<ApiKeyRow[]>([]);
  const [personas, setPersonas] = useState<PersonaRow[]>([]);
  const [models, setModels] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [confirmRevoke, setConfirmRevoke] = useState<ApiKeyRow | null>(null);
  const [busyRevoke, setBusyRevoke] = useState(false);
  // 创建 Key 对话框状态：名称、人设、额度、有效期与模型范围。
  const [createOpen, setCreateOpen] = useState(false);
  const [formName, setFormName] = useState("");
  const [formPersona, setFormPersona] = useState(NO_PERSONA);
  const [formAccountQuota, setFormAccountQuota] = useState(true);
  const [formQuota, setFormQuota] = useState("");
  const [formExpires, setFormExpires] = useState("");
  const [formAllModels, setFormAllModels] = useState(true);
  const [formModels, setFormModels] = useState<string[]>([]);
  const [formError, setFormError] = useState("");
  const [busyCreate, setBusyCreate] = useState(false);
  const [secret, setSecret] = useState<string | null>(null);
  const revision = useRef(0);
  const load = useCallback(async () => {
    const version = ++revision.current;
    setLoading(true);
    setError("");
    const [list, personaList, modelList] = await Promise.allSettled([
      siteCall<KeysValue>("/api/keys"),
      siteCall<{ items?: PersonaRow[] }>("/api/personas"),
      siteCall<{ items?: ModelRow[] }>("/api/models"),
    ]);
    if (version !== revision.current) return;
    if (list.status === "rejected") {
      setError(list.reason instanceof Error ? list.reason.message : "API Key 列表读取失败");
    } else {
      setKeys(list.value.items ?? []);
      setPersonas(personaList.status === "fulfilled" ? personaList.value.items ?? [] : []);
      setModels(
        modelList.status === "fulfilled"
          ? (modelList.value.items ?? [])
              .map((model) => model.model_id || model.id || "")
              .filter(Boolean)
          : [],
      );
    }
    setLoading(false);
  }, []);
  useEffect(() => {
    void load();
  }, [load]);
  const revoke = async (row: ApiKeyRow) => {
    setBusyRevoke(true);
    try {
      await siteCall(`/api/keys/${encodeURIComponent(String(row.id))}`, { method: "DELETE" });
      toast(intl.formatMessage({ id: "settings.account.keysRevoked" }));
      setConfirmRevoke(null);
      await load();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "撤销失败");
    } finally {
      setBusyRevoke(false);
    }
  };
  const bindPersona = async (row: ApiKeyRow, personaId: string) => {
    try {
      await siteCall(`/api/keys/${encodeURIComponent(String(row.id))}/persona`, {
        method: "PATCH",
        body: { persona_id: personaId === NO_PERSONA ? null : personaId },
      });
      toast(
        intl.formatMessage({
          id: personaId === NO_PERSONA ? "settings.account.personaUnbound" : "settings.account.personaBound",
        }),
      );
      await load();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "人设绑定失败");
    }
  };
  const createKey = async () => {
    setFormError("");
    if (!formName.trim()) {
      setFormError(intl.formatMessage({ id: "settings.account.keyNameError" }));
      return;
    }
    if (!formAllModels && formModels.length === 0) {
      setFormError(intl.formatMessage({ id: "settings.account.keyModelsEmpty" }));
      return;
    }
    setBusyCreate(true);
    try {
      const created = await siteCall<{ key?: string }>("/api/keys", {
        method: "POST",
        body: {
          name: formName.trim(),
          persona_id: formPersona === NO_PERSONA ? null : formPersona,
          quota: formAccountQuota ? null : Number(formQuota),
          models: formAllModels ? [] : formModels,
          expires_at: formExpires ? new Date(formExpires).toISOString() : null,
        },
      });
      setCreateOpen(false);
      setFormName("");
      setFormPersona(NO_PERSONA);
      setFormAccountQuota(true);
      setFormQuota("");
      setFormExpires("");
      setFormAllModels(true);
      setFormModels([]);
      if (created.key) setSecret(created.key);
      else toast(intl.formatMessage({ id: "settings.account.keySecretMissing" }));
      await load();
    } catch (reason) {
      setFormError(reason instanceof Error ? reason.message : "创建失败");
      await load();
    } finally {
      setBusyCreate(false);
    }
  };
  const unit = intl.formatMessage({ id: "settings.account.creditsUnit" });
  if (loading && !keys.length && !error) {
    return (
      <UsageEmptyState
        title={intl.formatMessage({ id: "settings.account.loading" })}
        description={intl.formatMessage({ id: "settings.account.loadingDescription" })}
      />
    );
  }
  return (
    <div className="space-y-4" data-testid="natsum-account-keys">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-ui-xs text-foreground-subtle">
          {intl.formatMessage({ id: "settings.account.keysSubtitle" })}
        </p>
        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-8"
            onClick={() => setPendingSettingsSectionIntent("usage")}
          >
            {intl.formatMessage({ id: "settings.account.keysViewUsage" })}
          </Button>
          <Button type="button" size="sm" className="h-8" onClick={() => setCreateOpen(true)}>
            <Plus className="size-3.5" />
            {intl.formatMessage({ id: "settings.account.keysCreate" })}
          </Button>
        </div>
      </div>
      {error && <ErrorNotice message={error} onRetry={() => void load()} />}
      {keys.length === 0 ? (
        <UsageEmptyState
          title={intl.formatMessage({ id: "settings.account.keysEmpty" })}
          description=""
        />
      ) : (
        <div className="divide-y divide-border overflow-hidden rounded-xl bg-surface">
          {keys.map((row) => (
            <div
              key={String(row.id)}
              className="flex min-w-0 flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3"
            >
              <div className="min-w-0 flex-1 basis-48">
                <div className="truncate text-ui-base font-medium text-foreground">
                  {row.name || "未命名"}
                </div>
                <div className="truncate font-mono text-ui-xs text-foreground-subtle">
                  {row.masked_key}
                </div>
              </div>
              <div className="text-ui-xs text-foreground-subtle">
                {row.quota == null
                  ? intl.formatMessage({ id: "settings.account.keysQuotaAccount" })
                  : `${formatCompactNumber(locale, row.quota)} ${unit}`}
                {row.used_credits != null && (
                  <div>
                    {intl.formatMessage(
                      { id: "settings.account.keysUsed" },
                      { credits: formatCompactNumber(locale, row.used_credits) },
                    )}
                  </div>
                )}
              </div>
              <div className="min-w-0 max-w-52 flex-1 truncate text-ui-xs text-foreground-subtle">
                {row.models?.length
                  ? row.models.join(" · ")
                  : intl.formatMessage({ id: "settings.account.keysModelsAll" })}
              </div>
              <div className="text-ui-xs text-foreground-subtle">
                {row.expires_at != null && row.expires_at > 0
                  ? new Date(
                      row.expires_at < 1e12 ? row.expires_at * 1000 : row.expires_at,
                    ).toLocaleString(locale)
                  : intl.formatMessage({ id: "settings.account.keysLongValid" })}
              </div>
              <span className="rounded-md border border-border px-1.5 py-0.5 text-ui-xs text-foreground-subtle">
                {keyStatusLabel(intl, row.status)}
              </span>
              <Select
                value={row.persona ? String(row.persona.id) : NO_PERSONA}
                onValueChange={(value) => void bindPersona(row, value)}
              >
                <SelectTrigger
                  size="sm"
                  className="h-8 w-36"
                  aria-label={intl.formatMessage({ id: "settings.account.keyPersona" })}
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={NO_PERSONA}>
                    {intl.formatMessage({ id: "settings.account.keyPersonaNone" })}
                  </SelectItem>
                  {personas.map((persona) => (
                    <SelectItem key={String(persona.id)} value={String(persona.id)}>
                      {persona.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-7 text-destructive"
                disabled={row.status === "revoked" || row.status === "disabled"}
                onClick={() => setConfirmRevoke(row)}
              >
                {intl.formatMessage({ id: "settings.account.keysRevoke" })}
              </Button>
            </div>
          ))}
        </div>
      )}
      <RefreshButton intl={intl} busy={loading} onClick={() => void load()} />
      <AlertDialog
        open={confirmRevoke !== null}
        onOpenChange={(open) => {
          if (!open) setConfirmRevoke(null);
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {intl.formatMessage({ id: "settings.account.keysRevokeTitle" })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {intl.formatMessage(
                { id: "settings.account.keysRevokeConfirm" },
                { name: confirmRevoke?.name || String(confirmRevoke?.id ?? "") },
              )}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={busyRevoke}>
              {intl.formatMessage({ id: "settings.account.keyCancel" })}
            </AlertDialogCancel>
            <AlertDialogAction
              disabled={busyRevoke}
              onClick={(event) => {
                event.preventDefault();
                if (confirmRevoke) void revoke(confirmRevoke);
              }}
            >
              {busyRevoke ? <LoaderCircle className="size-4 animate-spin" /> : null}
              {intl.formatMessage({ id: "settings.account.keysRevoke" })}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{intl.formatMessage({ id: "settings.account.keysCreate" })}</DialogTitle>
            <DialogDescription>
              {intl.formatMessage({ id: "settings.account.keyCreateHint" })}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <div className="space-y-1.5">
              <Label htmlFor="natsum-key-name">
                {intl.formatMessage({ id: "settings.account.keyName" })}
              </Label>
              <Input
                id="natsum-key-name"
                size="lg"
                className="h-10"
                value={formName}
                maxLength={50}
                placeholder={intl.formatMessage({ id: "settings.account.keyNamePlaceholder" })}
                autoComplete="off"
                disabled={busyCreate}
                onChange={(event) => setFormName(event.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <Label>{intl.formatMessage({ id: "settings.account.keyPersona" })}</Label>
              <Select
                value={formPersona}
                onValueChange={setFormPersona}
                disabled={busyCreate}
              >
                <SelectTrigger size="lg" className="h-10 w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={NO_PERSONA}>
                    {intl.formatMessage({ id: "settings.account.keyPersonaNone" })}
                  </SelectItem>
                  {personas.map((persona) => (
                    <SelectItem key={String(persona.id)} value={String(persona.id)}>
                      {persona.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <label className="flex items-center gap-2 text-ui-base">
              <Checkbox
                checked={formAccountQuota}
                onCheckedChange={(value) => setFormAccountQuota(value === true)}
              />
              {intl.formatMessage({ id: "settings.account.keyUseAccountQuota" })}
            </label>
            {!formAccountQuota && (
              <Input
                size="lg"
                className="h-10"
                type="number"
                min="0"
                step="0.01"
                value={formQuota}
                placeholder={intl.formatMessage({ id: "settings.account.keyQuota" })}
                disabled={busyCreate}
                onChange={(event) => setFormQuota(event.target.value)}
              />
            )}
            <div className="space-y-1.5">
              <Label htmlFor="natsum-key-expires">
                {intl.formatMessage({ id: "settings.account.keyExpires" })}
              </Label>
              <Input
                id="natsum-key-expires"
                size="lg"
                className="h-10"
                type="datetime-local"
                value={formExpires}
                disabled={busyCreate}
                onChange={(event) => setFormExpires(event.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <Label>{intl.formatMessage({ id: "settings.account.keyModels" })}</Label>
              <label className="flex items-center gap-2 text-ui-base">
                <Checkbox
                  checked={formAllModels}
                  onCheckedChange={(value) => setFormAllModels(value === true)}
                />
                {intl.formatMessage({ id: "settings.account.keysModelsAll" })}
              </label>
              {!formAllModels && (
                <div className="max-h-40 space-y-1 overflow-y-auto rounded-lg border border-border p-2">
                  {models.map((model) => (
                    <label key={model} className="flex items-center gap-2 text-ui-xs">
                      <Checkbox
                        checked={formModels.includes(model)}
                        onCheckedChange={(value) =>
                          setFormModels((current) =>
                            value === true
                              ? current.includes(model)
                                ? current
                                : [...current, model]
                              : current.filter((item) => item !== model),
                          )
                        }
                      />
                      <span className="font-mono">{model}</span>
                    </label>
                  ))}
                  {models.length === 0 && (
                    <p className="text-ui-xs text-foreground-subtle">
                      {intl.formatMessage({ id: "settings.account.keyNoModels" })}
                    </p>
                  )}
                </div>
              )}
            </div>
            {formError && (
              <Alert variant="destructive">
                <TriangleAlertIcon className="size-4" />
                <AlertDescription>{formError}</AlertDescription>
              </Alert>
            )}
          </div>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              size="lg"
              className="h-10"
              disabled={busyCreate}
              onClick={() => setCreateOpen(false)}
            >
              {intl.formatMessage({ id: "settings.account.keyCancel" })}
            </Button>
            <Button
              type="button"
              size="lg"
              className="h-10"
              disabled={busyCreate}
              onClick={() => void createKey()}
            >
              {busyCreate ? <LoaderCircle className="size-4 animate-spin" /> : null}
              {intl.formatMessage({ id: "settings.account.keyCreateSubmit" })}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <Dialog
        open={secret !== null}
        onOpenChange={(open) => {
          if (!open) setSecret(null);
        }}
      >
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{intl.formatMessage({ id: "settings.account.keyCreatedTitle" })}</DialogTitle>
            <DialogDescription>
              {intl.formatMessage({ id: "settings.account.keyCreatedHint" })}
            </DialogDescription>
          </DialogHeader>
          <code className="block break-all rounded-lg bg-surface p-3 font-mono text-ui-xs text-foreground">
            {secret}
          </code>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              size="lg"
              className="h-10"
              onClick={() => {
                void navigator.clipboard
                  .writeText(secret ?? "")
                  .then(() => toast(intl.formatMessage({ id: "settings.account.copied" })));
              }}
            >
              <Copy className="size-4" />
              {intl.formatMessage({ id: "settings.account.keyCopySecret" })}
            </Button>
            <Button type="button" size="lg" className="h-10" onClick={() => setSecret(null)}>
              {intl.formatMessage({ id: "settings.account.keyClose" })}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

// 资源/接口挂载基址：与 deeksuck/modules/api.js 的 natsumSitePath 同一规则。
function sitePrefix() {
  const base = typeof window === "undefined" ? undefined : (window as SiteWindow).__NATSUM_BASE_PATH__;
  return typeof base === "string" && /^\/(?:[A-Za-z0-9_-]+\/)*$/.test(base) ? base : "/";
}

function LoginHint({ intl }: { intl: IntlLike }) {
  return (
    <div className="space-y-4">
      <UsageEmptyState
        title={intl.formatMessage({ id: "settings.account.loginTitle" })}
        description={intl.formatMessage({ id: "settings.account.loginDescription" })}
      />
      <div className="flex justify-center">
        <Button
          type="button"
          size="lg"
          className="h-10 w-fit min-w-50 px-6"
          data-testid="natsum-account-login"
          onClick={openAccountDialog}
        >
          {intl.formatMessage({ id: "settings.account.loginAction" })}
        </Button>
      </div>
    </div>
  );
}

function RefreshButton({ intl, busy, onClick }: { intl: IntlLike; busy: boolean; onClick: () => void }) {
  return (
    <div className="flex justify-end">
      <Button
        type="button"
        variant="outline"
        size="sm"
        className="h-8 rounded-md bg-background"
        disabled={busy}
        onClick={onClick}
      >
        {busy ? <LoaderCircle className="size-3.5 animate-spin" /> : <RefreshCw className="size-3.5" />}
        {intl.formatMessage({ id: "settings.account.refresh" })}
      </Button>
    </div>
  );
}

function ErrorNotice({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <Alert variant="destructive">
      <TriangleAlertIcon className="size-4" />
      <AlertDescription>{message}</AlertDescription>
      <div className="col-start-2">
        <Button type="button" variant="outline" size="sm" className="h-7 w-fit" onClick={onRetry}>
          重试
        </Button>
      </div>
    </Alert>
  );
}

function BalancePanel({ intl, locale }: { intl: IntlLike; locale: string }) {
  const [data, setData] = useState<OverviewValue | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [copiedBaseUrl, setCopiedBaseUrl] = useState(false);
  const revision = useRef(0);
  const load = useCallback(async () => {
    const version = ++revision.current;
    setLoading(true);
    setError("");
    try {
      const value = await siteCall<OverviewValue>("/api/overview");
      if (version === revision.current) setData(value);
    } catch (reason) {
      if (version === revision.current) {
        setData(null);
        setError(reason instanceof Error ? reason.message : "余额读取失败");
      }
    } finally {
      if (version === revision.current) setLoading(false);
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);
  const credits = data?.credits ?? {};
  const unit = intl.formatMessage({ id: "settings.account.creditsUnit" });
  if (loading && !data) {
    return (
      <UsageEmptyState
        title={intl.formatMessage({ id: "settings.account.loading" })}
        description={intl.formatMessage({ id: "settings.account.loadingDescription" })}
      />
    );
  }
  const detail = [
    credits.reserved !== undefined
      ? `${intl.formatMessage({ id: "settings.account.balanceReserved" })} ${formatCompactNumber(locale, credits.reserved)} ${unit}`
      : "",
    credits.updated_at
      ? `${intl.formatMessage({ id: "settings.account.balanceUpdated" })} ${new Date(
          // 与 deeksuck 站点 date() 同一启发式：小于 1e12 的数值按秒解释。
          credits.updated_at < 1e12 ? credits.updated_at * 1000 : credits.updated_at,
        ).toLocaleString(locale)}`
      : "",
  ].filter(Boolean);
  return (
    <div className="space-y-4" data-testid="natsum-account-balance">
      <div className="grid gap-3 sm:grid-cols-3">
        <UsageMetricCard
          icon={Wallet}
          label={intl.formatMessage({ id: "settings.account.balanceAvailable" })}
          value={credits.balance == null ? "—" : formatCompactNumber(locale, credits.balance)}
          helper={unit}
        />
        <UsageMetricCard
          icon={Coins}
          label={intl.formatMessage({ id: "settings.account.balanceSpent" })}
          value={credits.total_spent == null ? "—" : formatCompactNumber(locale, credits.total_spent)}
          helper={unit}
        />
        <UsageMetricCard
          icon={Gift}
          label={intl.formatMessage({ id: "settings.account.balanceGift" })}
          value={credits.gift_balance == null ? "—" : formatCompactNumber(locale, credits.gift_balance)}
          helper={unit}
        />
      </div>
      {detail.length > 0 && <p className="text-ui-xs text-foreground-subtle">{detail.join(" · ")}</p>}
      {data?.api_base_url && (
        // API 接入：沿用站点概览页的 Base URL 信息层级，改为原生行卡＋复制按钮。
        <section className="space-y-2">
          <div className="text-ui-base font-medium text-foreground">
            {intl.formatMessage({ id: "settings.account.apiAccess" })}
          </div>
          <div className="flex items-center gap-2 rounded-xl bg-surface px-3.5 py-2.5">
            <code className="min-w-0 flex-1 truncate font-mono text-ui-xs text-foreground">
              {data.api_base_url}
            </code>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="h-7 shrink-0"
              onClick={() => {
                void navigator.clipboard.writeText(data.api_base_url ?? "").then(
                  () => {
                    setCopiedBaseUrl(true);
                    window.setTimeout(() => setCopiedBaseUrl(false), 2000);
                  },
                  () => toast(intl.formatMessage({ id: "settings.account.copyFailed" })),
                );
              }}
            >
              <Copy className="size-3.5" />
              {copiedBaseUrl
                ? intl.formatMessage({ id: "settings.account.copied" })
                : intl.formatMessage({ id: "settings.account.copyBaseUrl" })}
            </Button>
          </div>
        </section>
      )}
      {error && <ErrorNotice message={error} onRetry={() => void load()} />}
      <RefreshButton intl={intl} busy={loading} onClick={() => void load()} />
    </div>
  );
}

function PayOrderBox({
  intl,
  order,
  canScan,
  busy,
  reference,
  setReference,
  onSubmit,
  onCopy,
}: {
  intl: IntlLike;
  order: RechargeOrder;
  canScan: boolean;
  busy: boolean;
  reference: string;
  setReference: (value: string) => void;
  onSubmit: () => void;
  onCopy: () => void;
}) {
  const resource = `${sitePrefix()}natsum-files/v1/natsum/site-resource?path=${encodeURIComponent(
    `/api/recharge/orders/${encodeURIComponent(order.id)}/qr`,
  )}`;
  return (
    <div className="space-y-3 rounded-xl border border-border p-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-ui-base font-medium text-foreground">
          {intl.formatMessage({ id: "settings.account.orderTitle" })}
        </span>
        <code className="font-mono text-ui-xs text-foreground-subtle">{order.order_code}</code>
        <Button type="button" variant="ghost" size="sm" className="h-7" onClick={onCopy}>
          <Copy className="size-3.5" />
          {intl.formatMessage({ id: "settings.account.orderCopy" })}
        </Button>
      </div>
      <div className="flex flex-wrap gap-4">
        {canScan && (
          <img
            src={resource}
            width={180}
            height={180}
            alt={intl.formatMessage({ id: "settings.account.qrAlt" })}
            className="rounded-lg border border-border bg-white"
          />
        )}
        <div className="min-w-0 flex-1 space-y-2">
          <p className="text-ui-xs leading-5 text-foreground-subtle">
            {intl.formatMessage({ id: "settings.account.transactionHint" })}
          </p>
          <Input
            size="lg"
            className="h-10"
            inputMode="numeric"
            value={reference}
            placeholder={intl.formatMessage({ id: "settings.account.transactionRef" })}
            autoComplete="off"
            disabled={busy}
            onChange={(event) => setReference(event.target.value)}
          />
          <Button
            type="button"
            size="lg"
            className="h-10 w-full"
            disabled={busy || !reference.trim()}
            onClick={onSubmit}
          >
            {busy ? <LoaderCircle className="size-4 animate-spin" /> : null}
            {intl.formatMessage({ id: "settings.account.transactionSubmit" })}
          </Button>
        </div>
      </div>
    </div>
  );
}

function PlansPanel({ intl, locale }: { intl: IntlLike; locale: string }) {
  const billing = useContext(NatsumIntegration)?.siteBilling;
  const [data, setData] = useState<RechargeValue | null>(null);
  const [balance, setBalance] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [busyPlan, setBusyPlan] = useState("");
  const [busyOrder, setBusyOrder] = useState("");
  const [payingId, setPayingId] = useState("");
  const [reference, setReference] = useState("");
  const revision = useRef(0);
  const load = useCallback(async () => {
    const version = ++revision.current;
    setLoading(true);
    setError("");
    const [recharge, overview] = await Promise.allSettled([
      billing ? billing.catalog() : siteCall<RechargeValue>("/api/recharge"),
      siteCall<OverviewValue>("/api/overview"),
    ]);
    if (version !== revision.current) return;
    if (recharge.status === "rejected") {
      setData(null);
      setError(recharge.reason instanceof Error ? recharge.reason.message : "套餐读取失败");
    } else {
      setData(recharge.value);
      setBalance(
        overview.status === "fulfilled" ? overview.value.credits?.balance ?? null : null,
      );
    }
    setLoading(false);
  }, [billing]);
  useEffect(() => {
    void load();
  }, [load]);
  const current = data?.orders.find((order) => order.week_start === data.week_start);
  const selectPlan = async (plan: RechargePlan) => {
    setBusyPlan(plan.id);
    setError("");
    try {
      if (billing) await billing.checkout(plan.id);
      else await siteCall("/api/recharge/orders", { method: "POST", body: { plan: plan.id } });
      await load();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "订单创建失败");
    } finally {
      setBusyPlan("");
    }
  };
  const submitReference = async (order: RechargeOrder) => {
    setBusyOrder(order.id);
    setError("");
    try {
      if (billing) await billing.submit(order.id, reference.trim());
      else await siteCall(`/api/recharge/orders/${encodeURIComponent(order.id)}/submit`, {
        method: "POST",
        body: { transaction_ref: reference.trim() },
      });
      toast(intl.formatMessage({ id: "settings.account.referenceSubmitted" }));
      setReference("");
      setPayingId("");
      await load();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "流水提交失败");
    } finally {
      setBusyOrder("");
    }
  };
  const copyCode = async (order: RechargeOrder) => {
    try {
      await navigator.clipboard.writeText(order.order_code);
      toast(intl.formatMessage({ id: "settings.account.orderCopied" }));
    } catch {
      toast(intl.formatMessage({ id: "settings.account.copyFailed" }));
    }
  };
  if (loading && !data) {
    return (
      <UsageEmptyState
        title={intl.formatMessage({ id: "settings.account.loading" })}
        description={intl.formatMessage({ id: "settings.account.loadingDescription" })}
      />
    );
  }
  if (error && !data) return <ErrorNotice message={error} onRetry={() => void load()} />;
  const tierLabel = data?.tier_label || intl.formatMessage({ id: "settings.account.tierFree" });
  const unit = intl.formatMessage({ id: "settings.account.creditsUnit" });
  return (
    <div className="space-y-4" data-testid="natsum-account-plans">
      <section className="flex flex-col overflow-hidden rounded-xl bg-surface sm:flex-row sm:items-center">
        <div className="min-w-0 flex-1 px-4 py-3 text-center">
          <div className="truncate text-ui-lg font-medium text-foreground">{tierLabel}</div>
          <div className="mt-1 truncate text-ui-base text-foreground-subtle">
            {intl.formatMessage({ id: "settings.account.tierLabel" })}
          </div>
        </div>
        <div aria-hidden="true" className="hidden h-7 w-px bg-border sm:block" />
        <div className="min-w-0 flex-1 px-4 py-3 text-center">
          <div className="truncate text-ui-lg font-medium text-foreground">
            {balance == null ? "—" : formatCompactNumber(locale, balance)}
          </div>
          <div className="mt-1 truncate text-ui-base text-foreground-subtle">
            {intl.formatMessage({ id: "settings.account.currentBalance" })} · {unit}
          </div>
        </div>
      </section>
      {error && <ErrorNotice message={error} onRetry={() => void load()} />}
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {(data?.plans ?? []).map((plan) => {
          const disabled = Boolean(current) || data?.enabled === false || busyPlan === plan.id;
          return (
            <div key={plan.id} className="space-y-2 rounded-xl bg-surface p-4">
              <div className="text-ui-base font-medium text-foreground">{plan.name}</div>
              <div className="text-lg font-semibold text-foreground">{money(plan.amount_fen)}</div>
              <div className="text-ui-xs text-foreground-subtle">
                {formatCompactNumber(locale, plan.credits)} {unit}
              </div>
              <div className="text-ui-xs text-foreground-subtle">
                {plan.storage_gib} GiB ·{" "}
                {plan.persona_limit === null
                  ? intl.formatMessage({ id: "settings.account.personaUnlimited" })
                  : intl.formatMessage(
                      { id: "settings.account.personaCount" },
                      { count: plan.persona_limit },
                    )}
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-8 w-full rounded-md bg-background"
                disabled={disabled}
                onClick={() => void selectPlan(plan)}
              >
                {busyPlan === plan.id ? <LoaderCircle className="size-3.5 animate-spin" /> : null}
                {current?.plan === plan.id
                  ? intl.formatMessage({ id: "settings.account.planSelected" })
                  : data?.enabled === false
                  ? intl.formatMessage({ id: "settings.account.planClosed" })
                  : intl.formatMessage({ id: "settings.account.planSelect" })}
              </Button>
            </div>
          );
        })}
      </div>
      {current?.status === "pending" && (
        <PayOrderBox
          intl={intl}
          order={current}
          canScan={data?.enabled === true}
          busy={busyOrder === current.id}
          reference={reference}
          setReference={setReference}
          onSubmit={() => void submitReference(current)}
          onCopy={() => void copyCode(current)}
        />
      )}
      <section className="space-y-2">
        <div className="text-ui-base font-medium text-foreground">
          {intl.formatMessage({ id: "settings.account.historyTitle" })}
        </div>
        {(data?.orders ?? []).length === 0 ? (
          <UsageEmptyState
            title={intl.formatMessage({ id: "settings.account.historyEmpty" })}
            description=""
          />
        ) : (
          <div className="divide-y divide-border overflow-hidden rounded-xl bg-surface">
            {(data?.orders ?? []).map((order) => (
              <div key={order.id} className="space-y-2 px-4 py-3">
                <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
                  <div className="min-w-0">
                    <div className="truncate text-ui-base font-medium text-foreground">{order.name}</div>
                    <div className="truncate font-mono text-ui-xs text-foreground-subtle">
                      {order.order_code}
                    </div>
                  </div>
                  <div className="flex items-center gap-2 text-ui-base text-foreground-subtle">
                    <span>{money(order.amount_fen)}</span>
                    <span>
                      {formatCompactNumber(locale, order.credits)} {unit}
                    </span>
                    <span>{orderStatusLabel(intl, order.status)}</span>
                    {order.status === "pending" && order.id !== current?.id && (
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="h-7"
                        onClick={() => setPayingId(payingId === order.id ? "" : order.id)}
                      >
                        {intl.formatMessage({ id: "settings.account.payOrder" })}
                      </Button>
                    )}
                  </div>
                </div>
                {payingId === order.id && (
                  <PayOrderBox
                    intl={intl}
                    order={order}
                    canScan={false}
                    busy={busyOrder === order.id}
                    reference={reference}
                    setReference={setReference}
                    onSubmit={() => void submitReference(order)}
                    onCopy={() => void copyCode(order)}
                  />
                )}
              </div>
            ))}
          </div>
        )}
      </section>
      <RefreshButton intl={intl} busy={loading} onClick={() => void load()} />
    </div>
  );
}

export function AccountSettingsSection() {
  const { intl, locale } = useGloomIntl();
  const natsum = useContext(NatsumIntegration);
  const signedIn = Boolean(natsum?.username);
  const [tab, setTab] = useState<AccountTab>(() =>
    sessionStorage.getItem("natsum:account-tab") === "billing" ? "billing" : "balance",
  );
  useEffect(() => {
    sessionStorage.removeItem("natsum:account-tab");
    // 充值入口（natsum:billing-open）在分栏已打开时直接切到套餐页。
    const open = () => setTab("billing");
    window.addEventListener("natsum:billing-open", open);
    return () => window.removeEventListener("natsum:billing-open", open);
  }, []);
  if (!signedIn) return <LoginHint intl={intl} />;
  return (
    <Tabs value={tab} onValueChange={(value) => setTab(value as AccountTab)}>
      <TabsList className={USAGE_STATS_TABS_LIST_CLASS}>
        <TabsTrigger value="balance" className={USAGE_STATS_TABS_TRIGGER_CLASS}>
          {intl.formatMessage({ id: "settings.account.tabBalance" })}
        </TabsTrigger>
        <TabsTrigger value="billing" className={USAGE_STATS_TABS_TRIGGER_CLASS}>
          {intl.formatMessage({ id: "settings.account.tabPlans" })}
        </TabsTrigger>
        <TabsTrigger value="keys" className={USAGE_STATS_TABS_TRIGGER_CLASS}>
          {intl.formatMessage({ id: "settings.account.tabKeys" })}
        </TabsTrigger>
      </TabsList>
      <TabsContent value="balance">
        <BalancePanel intl={intl} locale={locale} />
      </TabsContent>
      <TabsContent value="billing">
        <PlansPanel intl={intl} locale={locale} />
      </TabsContent>
      <TabsContent value="keys">
        <KeysPanel intl={intl} locale={locale} />
      </TabsContent>
    </Tabs>
  );
}