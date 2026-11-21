// SPDX-License-Identifier: MIT
// 源自 Aneko 界面模板（原 AGPL-3.0-or-later），本项目内另以 MIT 授权，见 frontend/LICENSE
// Copyright (c) 2026 Skylar (github.com/baizi51676-source)

import type { ReactNode } from 'react';
import { AlertTriangle, Loader2, RefreshCw, ShieldAlert, WifiOff } from 'lucide-react';
import { Badge, Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { cn } from '@/lib/utils';

/**
 * 页面级共用构件。
 *
 * 四个业务页面原先各自复制了卡片容器、加载骨架和"没法用"的提示文案，
 * 这里统一成一处，改样式或改措辞只需改一份。
 */

/** 统一的分区卡片。 */
export function Panel({
  title,
  description,
  actions,
  children,
  className,
  bodyClassName,
}: {
  title?: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  children?: ReactNode;
  className?: string;
  bodyClassName?: string;
}) {
  return (
    <section className={cn('rounded-xl border border-border/60 bg-card p-4', className)}>
      {(title || actions) && (
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            {title ? (
              <div className="text-sm font-semibold text-foreground">{title}</div>
            ) : null}
            {description ? (
              <p className="mt-1 text-[11.5px] leading-relaxed text-muted-foreground">
                {description}
              </p>
            ) : null}
          </div>
          {actions ? <div className="flex shrink-0 items-center gap-1.5">{actions}</div> : null}
        </div>
      )}
      <div className={cn(title || actions ? 'mt-3' : '', bodyClassName)}>{children}</div>
    </section>
  );
}

/** 指标卡：标签 + 值，值可以是徽标或纯文本。 */
export function StatTile({
  label,
  value,
  tone = 'default',
}: {
  label: string;
  value: ReactNode;
  tone?: 'default' | 'ok' | 'warn' | 'muted';
}) {
  const toneClass =
    tone === 'ok'
      ? 'text-emerald-600 dark:text-emerald-400'
      : tone === 'warn'
        ? 'text-amber-600 dark:text-amber-400'
        : tone === 'muted'
          ? 'text-muted-foreground'
          : 'text-foreground';
  return (
    <div className="rounded-xl border border-border/60 bg-card p-4 shadow-xs">
      <div className="text-[11.5px] font-medium tracking-wide text-muted-foreground">{label}</div>
      <div className={cn('mt-2 text-[15px] font-semibold leading-snug', toneClass)}>{value}</div>
    </div>
  );
}

/** 启用 / 未启用徽标。 */
export function FeatureBadge({ on }: { on: boolean }) {
  return on ? <Badge tone="success">已启用</Badge> : <Badge tone="muted">未启用</Badge>;
}

/** 卡片骨架：首次加载时占位，避免页面从空白跳到内容。 */
export function LoadingTiles({ count = 4 }: { count?: number }) {
  return (
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4">
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="rounded-xl border border-border/60 bg-card p-4">
          <div className="sk-shimmer h-3 w-16 rounded" />
          <div className="sk-shimmer mt-3 h-5 w-24 rounded" />
        </div>
      ))}
    </div>
  );
}

/** 行内加载提示（重试、轮询时使用，不打断已渲染内容）。 */
export function InlineLoading({ text = '加载中…' }: { text?: string }) {
  return (
    <div className="flex items-center gap-2 text-[12.5px] text-muted-foreground">
      <Loader2 className="size-3.5 animate-spin" />
      {text}
    </div>
  );
}

export type FailureKind = 'offline' | 'timeout' | 'forbidden' | 'unsupported' | 'error';

const FAILURE_PRESET: Record<
  FailureKind,
  { icon: typeof AlertTriangle; title: string; hint: string; retryable: boolean }
> = {
  offline: {
    icon: WifiOff,
    title: '无法连接到 AstrBot',
    hint: '宿主未响应或页面运行在插件环境之外。请从 AstrBot 控制台重新打开本页面。',
    retryable: true,
  },
  timeout: {
    icon: AlertTriangle,
    title: '请求超时',
    hint: '宿主在规定时间内没有返回结果。可以稍后重试；若持续超时，请查看 AstrBot 日志。',
    retryable: true,
  },
  forbidden: {
    icon: ShieldAlert,
    title: '没有访问权限',
    hint: '当前会话无权访问该功能。请确认已登录 AstrBot 控制台，或以管理员身份重试。',
    retryable: false,
  },
  unsupported: {
    icon: AlertTriangle,
    title: '当前环境不支持',
    hint: '缺少该功能所需的依赖或模型能力。可在「环境配置」中检查依赖，或先配置对应的模型。',
    retryable: false,
  },
  error: {
    icon: AlertTriangle,
    title: '发生错误',
    hint: '操作未能完成。可以重试；若反复出现，请把此提示与插件日志一并反馈。',
    retryable: true,
  },
};

/**
 * 统一的失败状态。
 *
 * 加载失败、超时、权限不足、能力缺失都走这里，保证四种情况下的
 * 视觉与操作一致（标题 + 说明 + 可选重试），而不是各页各写一段文案。
 */
export function FailureState({
  kind = 'error',
  detail,
  onRetry,
  className,
}: {
  kind?: FailureKind;
  detail?: string;
  onRetry?: () => void;
  className?: string;
}) {
  const preset = FAILURE_PRESET[kind];
  return (
    <div
      className={cn(
        'flex flex-col items-center justify-center gap-3 rounded-xl border border-dashed border-border bg-card/40 px-6 py-11 text-center',
        className,
      )}
    >
      <div className="grid size-12 place-items-center rounded-full bg-muted text-muted-foreground">
        <preset.icon className="size-5" />
      </div>
      <div className="text-sm font-semibold text-foreground">{preset.title}</div>
      <div className="max-w-[46ch] text-[12px] leading-relaxed text-muted-foreground">
        {detail || preset.hint}
      </div>
      {onRetry && preset.retryable ? (
        <Button size="sm" variant="outline" onClick={onRetry}>
          <RefreshCw className="size-3.5" />
          重试
        </Button>
      ) : null}
    </div>
  );
}

/** 未在宿主内打开时的统一提示。 */
export function HostMissing() {
  return (
    <EmptyState
      title="请从 AstrBot 插件页面打开"
      description="当前页面不在插件宿主环境内，所有接口调用均不可用。"
    />
  );
}

/**
 * 把异常归类成 FailureKind。
 *
 * bridge 抛出的错误在宿主侧可能是网络错误、鉴权错误或超时，这里按文本特征
 * 粗分；分不出来的一律归为 error，至少保证 UI 一致。
 */
export function classifyFailure(error: unknown): FailureKind {
  const msg = String((error as Error)?.message ?? error ?? '').toLowerCase();
  if (!msg) return 'error';
  if (/timeout|timed out|超时/.test(msg)) return 'timeout';
  if (/401|403|forbidden|unauthor|权限|denied/.test(msg)) return 'forbidden';
  if (/network|fetch|connect|econnrefused|宿主|bridge/.test(msg)) return 'offline';
  return 'error';
}
