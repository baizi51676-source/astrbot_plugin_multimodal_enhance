// SPDX-License-Identifier: MIT
// 源自 Aneko 界面模板（原 AGPL-3.0-or-later），本项目内另以 MIT 授权，见 frontend/LICENSE
// Copyright (c) 2026 Skylar (github.com/baizi51676-source)

import { useCallback, useEffect, useState } from 'react';
import { AlertTriangle, Loader2, RefreshCw } from 'lucide-react';
import { bridge, hasBridge, type AppState, type AppStateBot } from '@/lib/bridge';
import {
  FailureState,
  FeatureBadge,
  HostMissing,
  LoadingTiles,
  Panel,
  StatTile,
  classifyFailure,
} from '@/components/common';
import { Button } from '@/components/ui/button';
import { useToast } from '@/components/ui/toast';

export default function OverviewPage() {
  const toast = useToast();
  const [state, setState] = useState<AppState | null>(null);
  const [loading, setLoading] = useState(true);
  const [failure, setFailure] = useState<ReturnType<typeof classifyFailure> | null>(null);
  const [detail, setDetail] = useState<string>('');
  const [tab, setTab] = useState<string>('default');

  const load = useCallback(async () => {
    if (!hasBridge()) return;
    setLoading(true);
    setFailure(null);
    try {
      const data = (await bridge.apiGet('state')) as AppState;
      setState(data);
    } catch (error) {
      setFailure(classifyFailure(error));
      setDetail((error as Error)?.message ?? '');
      toast.notify(`读取总览失败：${(error as Error).message}`, 'error');
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    void load();
  }, [load]);

  if (!hasBridge()) return <HostMissing />;

  const bots = state?.bots ?? [];
  const isDefault = tab === 'default';
  const bot: AppStateBot | null = isDefault ? null : (bots[Number(tab)] ?? null);
  const features = isDefault ? state?.features : bot?.features;
  const errors = state?.recent_errors ?? [];

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <Button size="sm" variant={isDefault ? 'primary' : 'ghost'} onClick={() => setTab('default')}>
            默认
          </Button>
          {bots.map((item, index) => (
            <Button
              key={index}
              size="sm"
              variant={tab === String(index) ? 'primary' : 'ghost'}
              onClick={() => setTab(String(index))}
            >
              {item.name || `Bot ${index + 1}`}
            </Button>
          ))}
        </div>
        <Button size="sm" variant="outline" onClick={() => void load()} disabled={loading}>
          {loading ? <Loader2 className="size-3.5 animate-spin" /> : <RefreshCw className="size-3.5" />}
          刷新
        </Button>
      </div>

      {failure ? (
        <FailureState kind={failure} detail={detail} onRetry={() => void load()} />
      ) : loading && !state ? (
        <LoadingTiles count={8} />
      ) : (
        <>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4">
            <StatTile label="当前视图" value={isDefault ? '默认配置（全局）' : bot?.name || '—'} />
            <StatTile
              label="总开关"
              value={state?.enabled ? '已启用' : '已停用'}
              tone={state?.enabled ? 'ok' : 'muted'}
            />
            <StatTile label="图片增强" value={<FeatureBadge on={!!features?.image} />} />
            <StatTile label="音频理解" value={<FeatureBadge on={!!features?.audio} />} />
            <StatTile label="视频理解" value={<FeatureBadge on={!!features?.video} />} />
            <StatTile label="分析中提示" value={<FeatureBadge on={!!features?.notice} />} />
            <StatTile
              label="图片转述注入"
              value={state?.caption_patch_installed ? '已安装' : '未安装'}
              tone={state?.caption_patch_installed ? 'ok' : 'warn'}
            />
            <StatTile
              label="图转文模型"
              value={state?.caption_provider || '（未配置）'}
              tone={state?.caption_provider ? 'default' : 'warn'}
            />
            <StatTile
              label="语音转文本"
              value={state?.stt_configured ? '已配置' : '（未配置）'}
              tone={state?.stt_configured ? 'default' : 'warn'}
            />
            <StatTile
              label="音频深度分析"
              value={state?.librosa ? 'librosa 可用' : '轻量模式'}
              tone={state?.librosa ? 'ok' : 'muted'}
            />
            <StatTile
              label="进行中的解析"
              value={String(state?.pipeline?.active_tasks ?? 0)}
              tone="muted"
            />
            <StatTile label="版本" value={state?.version || '—'} tone="muted" />
          </div>

          {!isDefault && bot ? (
            <Panel title="覆写项" description={`匹配目标：${bot.targets.length ? bot.targets.join('、') : '（未设置）'}`}>
              <div className="flex flex-wrap gap-1.5">
                {Object.keys(bot.overrides).length ? (
                  Object.entries(bot.overrides).map(([key, value]) => (
                    <span
                      key={key}
                      className="rounded-md border border-border/70 bg-surface px-2 py-1 font-mono text-[11.5px] text-foreground"
                    >
                      {key} = {JSON.stringify(value)}
                    </span>
                  ))
                ) : (
                  <span className="text-[12.5px] text-muted-foreground">
                    未覆写任何项（全部跟随默认配置）
                  </span>
                )}
              </div>
            </Panel>
          ) : null}

          {state?.capability_warnings?.length ? (
            <Panel
              className="border-warning/40 bg-warning/8"
              title={
                <span className="flex items-center gap-2 text-warning">
                  <AlertTriangle className="size-4" />
                  有 {state.capability_warnings.length} 项能力缺失，相关功能会自动跳过
                </span>
              }
            >
              <ul className="flex flex-col gap-2">
                {state.capability_warnings.map((item) => (
                  <li key={item.name} className="text-[12px] leading-relaxed">
                    <span className="font-medium text-foreground">{item.reason}</span>
                    <span className="text-muted-foreground"> —— {item.hint}</span>
                  </li>
                ))}
              </ul>
            </Panel>
          ) : null}

          <Panel
            title={
              <span className="flex items-center gap-2">
                <AlertTriangle className="size-4 text-muted-foreground" />
                最近错误日志
              </span>
            }
          >
            {errors.length ? (
              <ul className="flex flex-col gap-1.5">
                {errors.map((item, index) => (
                  <li key={index} className="font-mono text-[11.5px] text-muted-foreground">
                    [{item.time}] {item.msg}
                  </li>
                ))}
              </ul>
            ) : (
              <div className="text-[12.5px] text-muted-foreground">暂无</div>
            )}
          </Panel>
        </>
      )}
    </div>
  );
}
