// SPDX-License-Identifier: MIT
// 源自 Aneko 界面模板（原 AGPL-3.0-or-later），本项目内另以 MIT 授权，见 frontend/LICENSE
// Copyright (c) 2026 Skylar (github.com/baizi51676-source)

import { useCallback, useEffect, useMemo, useState } from 'react';
import { AlertTriangle, Loader2, Plus, RotateCcw, Save, Trash2, Undo2 } from 'lucide-react';
import {
  bridge,
  hasBridge,
  type BotRule,
  type ConfigMetaItem,
  type ConfigPayload,
  type ProviderOption,
  type SaveResult,
} from '@/lib/bridge';
import {
  FailureState,
  HostMissing,
  InlineLoading,
  Panel,
  classifyFailure,
} from '@/components/common';
import { Badge, Button } from '@/components/ui/button';
import { Field, Input, Textarea } from '@/components/ui/field';
import { Select } from '@/components/ui/select';
import { ToggleSwitch } from '@/components/ui/toggle-switch';
import { Dialog } from '@/components/ui/dialog';
import { useToast } from '@/components/ui/toast';

type Draft = {
  index: number;
  name: string;
  targets: string;
  overrides: Record<string, unknown>;
};

type ValidationError = { key: string; message: string };

function metaGroups(meta: ConfigMetaItem[]) {
  const map = new Map<string, ConfigMetaItem[]>();
  for (const item of meta) {
    if (!map.has(item.group)) map.set(item.group, []);
    map.get(item.group)!.push(item);
  }
  return [...map.entries()];
}

function asNumber(value: unknown): number {
  const n = Number(value);
  return Number.isFinite(n) ? n : 0;
}

/** 前端侧字段校验：只做「明显错误」的拦截，最终仍以服务端钳制为准。 */
function validateItem(
  item: ConfigMetaItem,
  value: unknown,
  limits: Record<string, [number, number]>,
): string | null {
  if (item.type === 'int') {
    const raw = value;
    if (raw === '' || raw === null || raw === undefined) return null;
    const n = Number(raw);
    if (!Number.isFinite(n)) return '请填写数字';
    if (!Number.isInteger(n)) return '请填写整数';
    const range = limits[item.key];
    if (range && (n < range[0] || n > range[1])) {
      return `取值范围 ${range[0]} ~ ${range[1]}`;
    }
    return null;
  }
  if (item.type === 'json') {
    if (value === '' || value === null || value === undefined) return null;
    if (!Array.isArray(value)) return '需要 JSON 数组';
    return null;
  }
  return null;
}

/** 单值比较：用于脏检测（JSON 字段按序列化后比较）。 */
function sameValue(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (typeof a === 'object' || typeof b === 'object') {
    try {
      return JSON.stringify(a) === JSON.stringify(b);
    } catch {
      return false;
    }
  }
  return String(a ?? '') === String(b ?? '');
}

function Control({
  item,
  value,
  disabled,
  secretSet,
  providers,
  onChange,
}: {
  item: ConfigMetaItem;
  value: unknown;
  disabled: boolean;
  secretSet: boolean;
  providers: ProviderOption[];
  onChange: (next: unknown) => void;
}) {
  if (item.type === 'bool') {
    return (
      <ToggleSwitch
        value={!!value}
        disabled={disabled}
        ariaLabel={item.label}
        onChange={(next) => onChange(next)}
      />
    );
  }
  if (item.type === 'int') {
    return (
      <Input
        type="number"
        value={String(asNumber(value))}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value === '' ? '' : Number(e.target.value))}
      />
    );
  }
  if (item.type === 'secret') {
    return (
      <Input
        type="password"
        value=""
        disabled={disabled}
        autoComplete="new-password"
        placeholder={secretSet ? '已设置，留空保持不变' : '未设置'}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  }
  if (item.type === 'select' || item.type === 'provider') {
    const options =
      item.type === 'select'
        ? (item.options ?? [])
        : [{ value: '', label: '（跟随 AstrBot 设置）' }, ...providers.map((p) => ({ value: p.id, label: p.label }))];
    return (
      <Select
        value={String(value ?? '')}
        disabled={disabled}
        options={options}
        ariaLabel={item.label}
        onChange={(next) => onChange(next)}
      />
    );
  }
  if (item.type === 'textarea' || item.type === 'json') {
    const text = item.type === 'json' ? JSON.stringify(value ?? [], null, 2) : String(value ?? '');
    return (
      <Textarea
        value={text}
        disabled={disabled}
        rows={4}
        onChange={(e) => {
          if (item.type !== 'json') {
            onChange(e.target.value);
            return;
          }
          try {
            onChange(JSON.parse(e.target.value));
          } catch {
            // 允许输入中间状态：保留原始文本，交由校验提示
            onChange(e.target.value);
          }
        }}
      />
    );
  }
  return (
    <Input
      value={String(value ?? '')}
      disabled={disabled}
      onChange={(e) => onChange(e.target.value)}
    />
  );
}

export default function ConfigPage() {
  const toast = useToast();
  const [payload, setPayload] = useState<ConfigPayload | null>(null);
  const [providers, setProviders] = useState<ProviderOption[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [failure, setFailure] = useState<ReturnType<typeof classifyFailure> | null>(null);
  const [failureDetail, setFailureDetail] = useState('');
  const [tab, setTab] = useState<string>('default');
  const [globalDraft, setGlobalDraft] = useState<Record<string, unknown>>({});
  const [botDraft, setBotDraft] = useState<Draft | null>(null);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [conflict, setConflict] = useState(false);

  const load = useCallback(async () => {
    if (!hasBridge()) return;
    setLoading(true);
    setFailure(null);
    try {
      const [cfg, prov] = await Promise.all([
        bridge.apiGet('config') as Promise<ConfigPayload>,
        bridge.apiGet('providers') as Promise<{ providers: ProviderOption[] }>,
      ]);
      setPayload(cfg);
      setProviders(prov.providers ?? []);
      setGlobalDraft({ ...(cfg.config ?? {}) });
      setBotDraft(null);
      setConflict(false);
    } catch (error) {
      setFailure(classifyFailure(error));
      setFailureDetail((error as Error)?.message ?? '');
      toast.notify(`读取配置失败：${(error as Error).message}`, 'error');
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    void load();
  }, [load]);

  const meta = payload?.meta ?? [];
  const bots = payload?.bots ?? [];
  const secretsSet = payload?.secrets_set ?? {};
  const defaults = payload?.defaults ?? {};
  const limits = payload?.limits ?? {};
  const groups = useMemo(() => metaGroups(meta), [meta]);

  useEffect(() => {
    if (tab === 'default') {
      setBotDraft(null);
      return;
    }
    const bot: BotRule | undefined = bots[Number(tab)];
    if (!bot) {
      setTab('default');
      return;
    }
    setBotDraft({
      index: Number(tab),
      name: bot.name ?? '',
      targets: (bot.targets ?? []).join(', '),
      overrides: JSON.parse(JSON.stringify(bot.overrides ?? {})) as Record<string, unknown>,
    });
  }, [tab, bots]);

  // ---- 脏检测：与已保存值逐项比较 ----
  const dirtyKeys = useMemo(() => {
    if (!payload) return [] as string[];
    const saved = payload.config ?? {};
    const keys: string[] = [];
    for (const item of meta) {
      // 密钥字段留空表示「不修改」，不参与脏检测
      if (item.type === 'secret') {
        if (globalDraft[item.key]) keys.push(item.key);
        continue;
      }
      if (!sameValue(globalDraft[item.key], saved[item.key])) keys.push(item.key);
    }
    return keys;
  }, [globalDraft, meta, payload]);

  const isDirty = dirtyKeys.length > 0;

  // ---- 字段校验 ----
  const errors: ValidationError[] = useMemo(() => {
    if (!payload) return [];
    const out: ValidationError[] = [];
    for (const item of meta) {
      const msg = validateItem(item, globalDraft[item.key], limits);
      if (msg) out.push({ key: item.key, message: msg });
    }
    return out;
  }, [globalDraft, meta, payload, limits]);

  const errorByKey = useMemo(() => {
    const m: Record<string, string> = {};
    for (const e of errors) m[e.key] = e.message;
    return m;
  }, [errors]);

  const saveGlobal = async () => {
    if (!hasBridge()) return;
    if (errors.length) {
      toast.notify(`有 ${errors.length} 项填写不合法，请先修正`, 'error');
      return;
    }
    setSaving(true);
    try {
      const res = (await bridge.apiPost('config', {
        patch: globalDraft,
        revision: payload?.revision,
      })) as SaveResult;
      if (res.conflict) {
        setConflict(true);
        toast.notify(res.message || '配置已在别处被修改，请重新读取', 'error');
        return;
      }
      toast.notify(
        res.saved ? '默认配置已保存并同步' : '配置已更新（落盘失败，仅本次生效）',
        res.saved ? 'success' : 'error',
      );
      await load();
    } catch (error) {
      toast.notify(`保存失败：${(error as Error).message}`, 'error');
    } finally {
      setSaving(false);
    }
  };

  const saveBot = async () => {
    if (!hasBridge() || !botDraft) return;
    setSaving(true);
    const targets = botDraft.targets
      .split(/[,，]/)
      .map((s) => s.trim())
      .filter(Boolean);
    try {
      const res = (await bridge.apiPost('bots/save', {
        index: botDraft.index,
        name: botDraft.name,
        bots: targets,
        overrides: botDraft.overrides,
      })) as SaveResult;
      toast.notify(
        res.saved ? 'Bot 配置已保存并同步' : '已更新（落盘失败，仅本次生效）',
        res.saved ? 'success' : 'error',
      );
      await load();
    } catch (error) {
      toast.notify(`保存失败：${(error as Error).message}`, 'error');
    } finally {
      setSaving(false);
    }
  };

  const addBot = async () => {
    if (!hasBridge()) return;
    try {
      const res = (await bridge.apiPost('bots/add', { name: '新Bot', bots: [] })) as { index?: number };
      await load();
      setTab(String(res.index ?? Math.max(0, bots.length)));
      toast.notify('已新增 Bot 配置，请填写备注名与匹配目标');
    } catch (error) {
      toast.notify(`新增失败：${(error as Error).message}`, 'error');
    }
  };

  const deleteBot = async () => {
    if (!hasBridge() || !botDraft) return;
    setDeleteOpen(false);
    try {
      await bridge.apiPost('bots/delete', { index: botDraft.index });
      setTab('default');
      await load();
      toast.notify('已删除');
    } catch (error) {
      toast.notify(`删除失败：${(error as Error).message}`, 'error');
    }
  };

  if (!hasBridge()) return <HostMissing />;
  if (failure) {
    return <FailureState kind={failure} detail={failureDetail} onRetry={() => void load()} />;
  }

  const isDefault = tab === 'default';

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <Button size="sm" variant={isDefault ? 'primary' : 'ghost'} onClick={() => setTab('default')}>
            默认配置
          </Button>
          {bots.map((bot, index) => (
            <Button
              key={index}
              size="sm"
              variant={tab === String(index) ? 'primary' : 'ghost'}
              onClick={() => setTab(String(index))}
            >
              {bot.name || `Bot ${index + 1}`}
            </Button>
          ))}
          <Button size="sm" variant="outline" onClick={() => void addBot()}>
            <Plus className="size-3.5" />
            新增
          </Button>
        </div>
        <div className="flex items-center gap-1.5">
          <Button size="sm" variant="ghost" onClick={() => void load()} disabled={loading}>
            <RotateCcw className="size-3.5" />
            重新读取
          </Button>
          <Button
            size="sm"
            variant="primary"
            disabled={saving}
            onClick={() => void (isDefault ? saveGlobal() : saveBot())}
          >
            {saving ? <Loader2 className="size-3.5 animate-spin" /> : <Save className="size-3.5" />}
            保存
          </Button>
        </div>
      </div>

      <p className="text-[12px] leading-relaxed text-muted-foreground">
        默认配置 + 每个 Bot 分页覆写（未覆写的项自动跟随默认）；与 AstrBot 插件配置为同一份文件，双向同步。
      </p>

      {conflict ? (
        <Panel
          className="border-warning/40 bg-warning/8"
          title={
            <span className="flex items-center gap-2 text-warning">
              <AlertTriangle className="size-4" />
              配置已被其他页面修改
            </span>
          }
          description="为避免覆盖别人的改动，本次保存已取消。请重新读取后再修改。"
          actions={
            <Button size="sm" variant="outline" onClick={() => void load()}>
              重新读取
            </Button>
          }
        />
      ) : null}

      {isDefault ? (
        <>
          {isDirty ? (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border/60 bg-surface px-3 py-2">
              <span className="text-[12px] text-muted-foreground">
                有 <strong className="text-foreground">{dirtyKeys.length}</strong> 项未保存的修改
              </span>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  setGlobalDraft({ ...(payload?.config ?? {}) });
                            }}
              >
                放弃修改
              </Button>
            </div>
          ) : null}

          {errors.length ? (
            <div className="rounded-lg border border-destructive/40 bg-destructive/8 px-3 py-2 text-[12px] text-destructive">
              有 {errors.length} 项填写不合法：{errors.map((e) => e.message).join('；')}
            </div>
          ) : null}

          {loading && !payload ? (
            <InlineLoading text="加载配置…" />
          ) : (
            groups.map(([group, items]) => (
              <Panel key={group} title={group}>
                <div className="grid gap-3 md:grid-cols-2">
                  {items.map((item) => {
                    const dirty = dirtyKeys.includes(item.key);
                    const err = errorByKey[item.key];
                    const defaultText =
                      item.type !== 'secret' && defaults[item.key] !== undefined
                        ? `默认：${JSON.stringify(defaults[item.key])}`
                        : undefined;
                    return (
                      <Field
                        key={item.key}
                        label={
                          <span className="flex items-center gap-1.5">
                            {item.label}
                            {dirty ? <Badge tone="accent">未保存</Badge> : null}
                          </span>
                        }
                        hint={
                          err ? undefined : [item.hint, defaultText].filter(Boolean).join(' · ') || undefined
                        }
                        error={err ?? undefined}
                      >
                        <Control
                          item={item}
                          value={globalDraft[item.key]}
                          disabled={false}
                          secretSet={!!secretsSet[item.key]}
                          providers={providers}
                          onChange={(next) => {
                            setGlobalDraft((prev) => ({ ...prev, [item.key]: next }));
                                          }}
                        />
                      </Field>
                    );
                  })}
                </div>
              </Panel>
            ))
          )}
        </>
      ) : botDraft ? (
        <>
          <Panel>
            <div className="grid gap-3 md:grid-cols-2">
              <Field label="备注名" hint="仅用于本页展示，方便区分不同 Bot。">
                <Input
                  value={botDraft.name}
                  placeholder="例如：主账号"
                  onChange={(e) => setBotDraft({ ...botDraft, name: e.target.value })}
                />
              </Field>
              <Field label="匹配目标" hint="平台实例 ID 或 QQ 号，逗号分隔。">
                <Input
                  value={botDraft.targets}
                  placeholder="例如：snowluma, 1234567890"
                  onChange={(e) => setBotDraft({ ...botDraft, targets: e.target.value })}
                />
              </Field>
            </div>
            <div className="mt-3">
              <Button size="sm" variant="destructive" onClick={() => setDeleteOpen(true)}>
                <Trash2 className="size-3.5" />
                删除此 Bot 配置
              </Button>
            </div>
          </Panel>

          {groups.map(([group, items]) => {
            const visible = items.filter((i) => i.scope !== 'system');
            if (!visible.length) return null;
            return (
              <Panel key={group} title={group}>
                <div className="grid gap-3 md:grid-cols-2">
                  {visible.map((item) => {
                    const overridden = Object.prototype.hasOwnProperty.call(
                      botDraft.overrides,
                      item.key,
                    );
                    return (
                      <Field key={item.key} label={item.label} hint={item.hint}>
                        <div className="flex items-center gap-1.5">
                          <Badge tone={overridden ? 'accent' : 'muted'}>
                            {overridden ? '已覆写' : '跟随默认'}
                          </Badge>
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => {
                              const next = { ...botDraft.overrides };
                              if (overridden) delete next[item.key];
                              else next[item.key] = globalDraft[item.key];
                              setBotDraft({ ...botDraft, overrides: next });
                            }}
                          >
                            {overridden ? (
                              <>
                                <Undo2 className="size-3" />
                                恢复默认
                              </>
                            ) : (
                              '覆写此值'
                            )}
                          </Button>
                        </div>
                        <Control
                          item={item}
                          value={overridden ? botDraft.overrides[item.key] : globalDraft[item.key]}
                          disabled={!overridden}
                          secretSet={!!secretsSet[item.key]}
                          providers={providers}
                          onChange={(next) =>
                            setBotDraft({
                              ...botDraft,
                              overrides: { ...botDraft.overrides, [item.key]: next },
                            })
                          }
                        />
                      </Field>
                    );
                  })}
                </div>
              </Panel>
            );
          })}
        </>
      ) : null}

      <Dialog
        open={deleteOpen}
        onClose={() => setDeleteOpen(false)}
        title="删除 Bot 配置"
        description={`确认删除「${botDraft?.name || '该 Bot'}」的覆写配置？该操作不可撤销，删除后该 Bot 将全部跟随默认配置。`}
        footer={
          <div className="flex justify-end gap-2">
            <Button size="sm" variant="ghost" onClick={() => setDeleteOpen(false)}>
              取消
            </Button>
            <Button size="sm" variant="destructive" onClick={() => void deleteBot()}>
              确认删除
            </Button>
          </div>
        }
      />
    </div>
  );
}
