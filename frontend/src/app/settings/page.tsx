"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { ArrowDownUp, ArrowLeftRight, Check, LogOut, RotateCcw, Settings as SettingsIcon } from "lucide-react";
import { api, clearAuthToken } from "@/lib/api-client";
import { AppSettings, resetSettings, useSettings } from "@/lib/settings";

type Opt<K extends keyof AppSettings> = { value: AppSettings[K]; label: string; desc?: string; icon?: any };

function OptionGroup<K extends keyof AppSettings>({
  name,
  options,
  value,
  onChange,
  cards = false,
}: {
  name: string;
  options: Opt<K>[];
  value: AppSettings[K];
  onChange: (v: AppSettings[K]) => void;
  cards?: boolean;
}) {
  if (cards) {
    return (
      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2" role="radiogroup" aria-label={name}>
        {options.map((o) => {
          const active = o.value === value;
          const Icon = o.icon;
          return (
            <button
              key={String(o.value)}
              role="radio"
              aria-checked={active}
              onClick={() => onChange(o.value)}
              className={`relative flex items-start gap-3 rounded-xl border p-3.5 text-left transition ${
                active ? "border-rose-300 bg-rose-50/70" : "border-line bg-surface hover:border-line-strong"
              }`}
            >
              {Icon && (
                <span
                  className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg ${
                    active ? "bg-rose-500 text-white" : "bg-sunken text-ink-soft"
                  }`}
                >
                  <Icon size={17} />
                </span>
              )}
              <span className="min-w-0">
                <span className={`block text-[13px] font-semibold ${active ? "text-rose-600" : "text-ink"}`}>
                  {o.label}
                </span>
                {o.desc && <span className="mt-0.5 block text-[12px] leading-snug text-ink-muted">{o.desc}</span>}
              </span>
              {active && <Check size={15} className="absolute right-3 top-3 text-rose-500" />}
            </button>
          );
        })}
      </div>
    );
  }
  return (
    <div className="seg flex w-full sm:w-auto" role="radiogroup" aria-label={name}>
      {options.map((o) => (
        <button
          key={String(o.value)}
          role="radio"
          aria-checked={o.value === value}
          onClick={() => onChange(o.value)}
          className={`seg-item flex-1 whitespace-nowrap px-3 sm:flex-none ${o.value === value ? "seg-item-active" : ""}`}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

function Row({ title, desc, children }: { title: string; desc?: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-2.5 border-b border-line px-4 py-4 last:border-b-0 sm:flex-row sm:items-center sm:justify-between sm:px-5">
      <div className="min-w-0">
        <div className="text-[13px] font-medium text-ink">{title}</div>
        {desc && <div className="mt-0.5 text-[12px] text-ink-muted">{desc}</div>}
      </div>
      <div className="shrink-0">{children}</div>
    </div>
  );
}

export default function SettingsPage() {
  const router = useRouter();
  const [s, update] = useSettings();
  const [authEnabled, setAuthEnabled] = useState(false);
  const [saved, setSaved] = useState(false);
  const [paperCapital, setPaperCapital] = useState("100000");
  const [paperInfo, setPaperInfo] = useState<{ total_equity: number; cash: number; trade_count: number } | null>(null);
  const [paperMsg, setPaperMsg] = useState<string | null>(null);
  const [paperBusy, setPaperBusy] = useState(false);
  const [confirmReset, setConfirmReset] = useState(false);
  const [emailCfg, setEmailCfg] = useState({
    enabled: false,
    smtp_host: "",
    smtp_port: 465,
    use_ssl: true,
    smtp_user: "",
    smtp_password: "",
    to_email: "",
  });
  const [emailMsg, setEmailMsg] = useState<string | null>(null);
  const [emailBusy, setEmailBusy] = useState(false);
  const [digestBusy, setDigestBusy] = useState(false);
  const [digestMsg, setDigestMsg] = useState<string | null>(null);

  useEffect(() => {
    api.auth
      .status()
      .then((res) => setAuthEnabled(Boolean(res.auth_enabled)))
      .catch(() => {});
    api.paper
      .summary()
      .then((res) => {
        setPaperCapital(String(res.initial_capital));
        setPaperInfo({ total_equity: res.total_equity, cash: res.cash, trade_count: res.trade_count });
      })
      .catch(() => {});
    api.alerts
      .getEmailConfig()
      .then((res) => setEmailCfg(res))
      .catch(() => {});
  }, []);

  async function saveEmail() {
    setEmailBusy(true);
    setEmailMsg(null);
    try {
      const saved = await api.alerts.saveEmailConfig(emailCfg);
      setEmailCfg(saved);
      setEmailMsg("邮件告警配置已保存");
    } catch (e: any) {
      setEmailMsg(e?.message || "保存失败");
    } finally {
      setEmailBusy(false);
    }
  }

  async function handleSendDigestNow() {
    setDigestBusy(true);
    setDigestMsg(null);
    try {
      const res = await api.alerts.sendDailyDigest();
      if (!res.sent) {
        setDigestMsg(res.reason || "未发送");
      } else {
        setDigestMsg(res.email_sent ? "收盘日报已写入右上角通知并同步发送邮件" : "收盘日报已写入右上角通知（邮件未开启）");
        if (res.title) {
          window.dispatchEvent(
            new CustomEvent("equitymind:notify", {
              detail: { title: res.title, body: res.body || "", level: "success" },
            })
          );
        }
      }
    } catch (e: any) {
      setDigestMsg(e?.message || "发送失败");
    } finally {
      setDigestBusy(false);
    }
  }

  async function sendTestEmail() {
    setEmailBusy(true);
    setEmailMsg(null);
    try {
      await api.alerts.saveEmailConfig(emailCfg);
      await api.alerts.testEmail();
      setEmailMsg("测试邮件已发送，请检查收件箱");
    } catch (e: any) {
      setEmailMsg(e?.message || "测试邮件发送失败");
    } finally {
      setEmailBusy(false);
    }
  }

  async function savePaperCapital() {
    const val = Number(paperCapital);
    if (!Number.isFinite(val) || val <= 0) {
      setPaperMsg("请输入大于 0 的初始资金");
      return;
    }
    setPaperBusy(true);
    setPaperMsg(null);
    try {
      const res = await api.paper.updateConfig(val);
      setPaperCapital(String(res.initial_capital));
      setPaperInfo({ total_equity: res.total_equity, cash: res.cash, trade_count: res.trade_count });
      setSaved(true);
      window.setTimeout(() => setSaved(false), 1200);
    } catch (e: any) {
      setPaperMsg(e?.message || "保存失败");
    } finally {
      setPaperBusy(false);
    }
  }

  async function handleResetPaper() {
    const val = Number(paperCapital);
    setPaperBusy(true);
    setPaperMsg(null);
    try {
      const res = await api.paper.reset(Number.isFinite(val) && val > 0 ? val : undefined);
      setPaperCapital(String(res.initial_capital));
      setPaperInfo({ total_equity: res.total_equity, cash: res.cash, trade_count: res.trade_count });
      setConfirmReset(false);
      setPaperMsg("模拟盘已重置，持仓与成交记录已清空");
    } catch (e: any) {
      setPaperMsg(e?.message || "重置失败");
    } finally {
      setPaperBusy(false);
    }
  }

  function set(patch: Partial<AppSettings>) {
    update(patch);
    setSaved(true);
    window.setTimeout(() => setSaved(false), 1200);
  }

  return (
    <div className="mx-auto max-w-3xl space-y-4 p-4 animate-fade-in md:space-y-6 md:p-8">
      <header className="flex items-center justify-between">
        <div className="flex items-center gap-2.5">
          <SettingsIcon size={20} className="text-rose-500" />
          <h1 className="text-[20px] font-semibold tracking-tight text-ink">设置</h1>
        </div>
        <span className={`text-[12px] text-down transition-opacity ${saved ? "opacity-100" : "opacity-0"}`}>
          已保存
        </span>
      </header>

      <section className="card overflow-hidden">
        <div className="card-header px-4 sm:px-5">
          <div className="card-title">财报阅读</div>
        </div>
        <div className="space-y-3 border-b border-line px-4 py-4 sm:px-5">
          <div>
            <div className="text-[13px] font-medium text-ink">翻页方式</div>
            <div className="mt-0.5 text-[12px] text-ink-muted">打开 PDF 后怎么看下一页，不再需要点按钮</div>
          </div>
          <OptionGroup<"readerMode">
            name="翻页方式"
            cards
            value={s.readerMode}
            onChange={(v) => set({ readerMode: v })}
            options={[
              { value: "scroll", label: "竖向连续滚动", desc: "所有页上下排成一列，像网页一样一直往下滑", icon: ArrowDownUp },
              { value: "swipe", label: "横向滑动翻页", desc: "一次看一整页，左右滑动（或方向键）翻到上一页、下一页", icon: ArrowLeftRight },
            ]}
          />
        </div>
        <Row title="默认缩放" desc="之后仍可以用阅读器上的放大、缩小按钮微调">
          <OptionGroup<"pdfFit">
            name="默认缩放"
            value={s.pdfFit}
            onChange={(v) => set({ pdfFit: v })}
            options={[
              { value: "auto", label: "自动" },
              { value: "width", label: "适应宽度" },
              { value: "page", label: "适应整页" },
            ]}
          />
        </Row>
      </section>

      <section className="card overflow-hidden">
        <div className="card-header px-4 sm:px-5">
          <div className="card-title">界面</div>
        </div>
        <Row title="AI 回答字号">
          <OptionGroup<"chatFontSize">
            name="AI 回答字号"
            value={s.chatFontSize}
            onChange={(v) => set({ chatFontSize: v })}
            options={[
              { value: "sm", label: "小" },
              { value: "md", label: "标准" },
              { value: "lg", label: "大" },
            ]}
          />
        </Row>
        <Row title="AI 问答栏" desc="仅电脑端：打开财报精读时是否展开右侧 AI 问答">
          <OptionGroup<"chatPanelDefault">
            name="AI 问答栏"
            value={s.chatPanelDefault}
            onChange={(v) => set({ chatPanelDefault: v })}
            options={[
              { value: "open", label: "展开" },
              { value: "closed", label: "收起" },
            ]}
          />
        </Row>
        <Row title="文档库栏" desc="仅电脑端：自动 = 屏幕够宽才展开">
          <OptionGroup<"docLibraryDefault">
            name="文档库栏"
            value={s.docLibraryDefault}
            onChange={(v) => set({ docLibraryDefault: v })}
            options={[
              { value: "auto", label: "自动" },
              { value: "open", label: "展开" },
              { value: "closed", label: "收起" },
            ]}
          />
        </Row>
      </section>

      <section className="card overflow-hidden">
        <div className="card-header px-4 sm:px-5">
          <div className="card-title">模拟盘</div>
        </div>
        <Row
          title="初始资金 (元)"
          desc={
            paperInfo
              ? `当前总资产 ¥${paperInfo.total_equity.toLocaleString("zh-CN", { minimumFractionDigits: 2 })} · 已有 ${paperInfo.trade_count} 笔成交`
              : "设置模拟盘账户的初始本金"
          }
        >
          <div className="flex flex-wrap items-center gap-2">
            {[100000, 500000, 1000000].map((preset) => (
              <button
                key={preset}
                type="button"
                onClick={() => setPaperCapital(String(preset))}
                className="rounded-lg border border-line px-2 py-1 text-[11px] text-ink-soft hover:bg-sunken"
              >
                {preset / 10000}万
              </button>
            ))}
            <input
              type="number"
              min="1"
              step="any"
              value={paperCapital}
              onChange={(e) => setPaperCapital(e.target.value)}
              className="input num h-8 w-32 text-[12px]"
            />
            <button
              type="button"
              onClick={savePaperCapital}
              disabled={paperBusy}
              className="btn-primary h-8 px-3 text-[12px]"
            >
              保存
            </button>
          </div>
        </Row>
        <Row title="重置模拟盘" desc="清空全部持仓和交易记录，按上方初始资金重新开始">
          {confirmReset ? (
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={handleResetPaper}
                disabled={paperBusy}
                className="btn h-8 bg-[#B84A4A] px-3 text-[12px] text-white hover:opacity-90"
              >
                确认清空重置
              </button>
              <button
                type="button"
                onClick={() => setConfirmReset(false)}
                className="btn-outline h-8 px-2.5 text-[12px]"
              >
                取消
              </button>
            </div>
          ) : (
            <button
              type="button"
              onClick={() => setConfirmReset(true)}
              className="btn-outline h-8 px-3 text-[12px] text-up hover:text-up"
            >
              <RotateCcw size={13} /> 重置模拟盘
            </button>
          )}
        </Row>
        {paperMsg && <div className="px-4 py-2.5 text-[12px] text-rose-600 sm:px-5">{paperMsg}</div>}
      </section>

      <section className="card overflow-hidden">
        <div className="card-header px-4 sm:px-5">
          <div className="card-title">财务排雷与收盘日报</div>
        </div>
        <Row title="个股财务排雷红绿灯" desc="在个股深度页展示 8 项确定性财务风险红/黄/绿灯标签">
          <button
            type="button"
            onClick={() => set({ showRedFlags: !s.showRedFlags })}
            className={`h-8 rounded-lg px-3 text-[12px] font-medium transition ${
              s.showRedFlags ? "bg-rose-500 text-white" : "border border-line bg-surface text-ink-soft"
            }`}
          >
            {s.showRedFlags ? "已开启" : "已关闭"}
          </button>
        </Row>
        <Row title="交易日收盘自动日报（15:35）" desc="每周一至周五收盘后自动推送到右上角通知，已配邮件时同步发送">
          <button
            type="button"
            onClick={() => set({ dailyDigestEnabled: !s.dailyDigestEnabled })}
            className={`h-8 rounded-lg px-3 text-[12px] font-medium transition ${
              s.dailyDigestEnabled ? "bg-rose-500 text-white" : "border border-line bg-surface text-ink-soft"
            }`}
          >
            {s.dailyDigestEnabled ? "已开启" : "已关闭"}
          </button>
        </Row>
        <Row title="模拟盘今日盈亏通知" desc="收盘日报中包含模拟盘当日持仓盈亏、总资产与累计收益率">
          <button
            type="button"
            onClick={() => set({ digestPaperPnl: !s.digestPaperPnl })}
            className={`h-8 rounded-lg px-3 text-[12px] font-medium transition ${
              s.digestPaperPnl ? "bg-rose-500 text-white" : "border border-line bg-surface text-ink-soft"
            }`}
          >
            {s.digestPaperPnl ? "已开启" : "已关闭"}
          </button>
        </Row>
        <Row title="自选股今日涨跌排行" desc="收盘日报中按涨跌幅从高到低汇总所有真实自选股今日表现">
          <button
            type="button"
            onClick={() => set({ digestWatchlistRank: !s.digestWatchlistRank })}
            className={`h-8 rounded-lg px-3 text-[12px] font-medium transition ${
              s.digestWatchlistRank ? "bg-rose-500 text-white" : "border border-line bg-surface text-ink-soft"
            }`}
          >
            {s.digestWatchlistRank ? "已开启" : "已关闭"}
          </button>
        </Row>
        <Row title="当天价格 / 估值 / 财报告警汇总" desc="收盘日报中汇总当天全部已触发的价格、估值、财务红灯与新财报提醒">
          <button
            type="button"
            onClick={() => set({ digestAlertsSummary: !s.digestAlertsSummary })}
            className={`h-8 rounded-lg px-3 text-[12px] font-medium transition ${
              s.digestAlertsSummary ? "bg-rose-500 text-white" : "border border-line bg-surface text-ink-soft"
            }`}
          >
            {s.digestAlertsSummary ? "已开启" : "已关闭"}
          </button>
        </Row>
        <Row title="立即预览并发送收盘日报" desc={digestMsg || "按上方已开启的模块立刻生成一条今日收盘日报通知"}>
          <button
            type="button"
            onClick={handleSendDigestNow}
            disabled={digestBusy}
            className="btn-outline h-8 px-3 text-[12px]"
          >
            {digestBusy ? "生成中..." : "立即发送一次"}
          </button>
        </Row>
      </section>

      <section className="card overflow-hidden">
        <div className="card-header px-4 sm:px-5">
          <div className="card-title">邮件告警通知</div>
        </div>
        <Row title="开启邮件推送" desc="告警中心触发提醒时，同步发送邮件通知">
          <button
            type="button"
            onClick={() => setEmailCfg((c) => ({ ...c, enabled: !c.enabled }))}
            className={`h-8 rounded-lg px-3 text-[12px] font-medium transition ${
              emailCfg.enabled ? "bg-rose-500 text-white" : "border border-line bg-surface text-ink-soft"
            }`}
          >
            {emailCfg.enabled ? "已开启" : "已关闭"}
          </button>
        </Row>
        <div className="grid grid-cols-1 gap-3 border-b border-line px-4 py-4 sm:grid-cols-2 sm:px-5">
          <div>
            <label className="mb-1 block text-[11px] text-ink-muted">SMTP 服务器（如 smtp.qq.com / smtp.163.com）</label>
            <input
              value={emailCfg.smtp_host}
              onChange={(e) => setEmailCfg((c) => ({ ...c, smtp_host: e.target.value }))}
              placeholder="smtp.qq.com"
              className="input h-8 text-[12px]"
            />
          </div>
          <div className="flex items-end gap-2">
            <div className="flex-1">
              <label className="mb-1 block text-[11px] text-ink-muted">端口（SSL 常用 465 / TLS 常用 587）</label>
              <input
                type="number"
                value={emailCfg.smtp_port}
                onChange={(e) => setEmailCfg((c) => ({ ...c, smtp_port: Number(e.target.value) || 465 }))}
                className="input num h-8 text-[12px]"
              />
            </div>
            <label className="flex h-8 cursor-pointer items-center gap-1.5 rounded-lg border border-line px-2.5 text-[12px] text-ink-soft">
              <input
                type="checkbox"
                checked={emailCfg.use_ssl}
                onChange={(e) => setEmailCfg((c) => ({ ...c, use_ssl: e.target.checked }))}
              />
              SSL
            </label>
          </div>
          <div>
            <label className="mb-1 block text-[11px] text-ink-muted">发件邮箱账号</label>
            <input
              value={emailCfg.smtp_user}
              onChange={(e) => setEmailCfg((c) => ({ ...c, smtp_user: e.target.value }))}
              placeholder="yourname@qq.com"
              className="input h-8 text-[12px]"
            />
          </div>
          <div>
            <label className="mb-1 block text-[11px] text-ink-muted">邮箱授权码 / 密码</label>
            <input
              type="password"
              value={emailCfg.smtp_password}
              onChange={(e) => setEmailCfg((c) => ({ ...c, smtp_password: e.target.value }))}
              placeholder="SMTP 授权码"
              className="input h-8 text-[12px]"
            />
          </div>
          <div className="sm:col-span-2">
            <label className="mb-1 block text-[11px] text-ink-muted">收件邮箱（留空默认发给发件邮箱）</label>
            <input
              value={emailCfg.to_email}
              onChange={(e) => setEmailCfg((c) => ({ ...c, to_email: e.target.value }))}
              placeholder="receiver@example.com"
              className="input h-8 text-[12px]"
            />
          </div>
          <div className="flex flex-wrap items-center gap-2 sm:col-span-2">
            <button type="button" onClick={saveEmail} disabled={emailBusy} className="btn-primary h-8 px-3.5 text-[12px]">
              保存配置
            </button>
            <button type="button" onClick={sendTestEmail} disabled={emailBusy} className="btn-outline h-8 px-3 text-[12px]">
              发送测试邮件
            </button>
            {emailMsg && <span className="text-[12px] text-rose-600">{emailMsg}</span>}
          </div>
        </div>
      </section>

      <section className="card overflow-hidden">
        <div className="card-header px-4 sm:px-5">
          <div className="card-title">其他</div>
        </div>
        <Row title="恢复默认设置" desc="全部配置保存在服务器后端，切换浏览器或设备自动同步">
          <button onClick={() => { resetSettings(); setSaved(true); window.setTimeout(() => setSaved(false), 1200); }} className="btn-outline h-8 px-3 text-[12px]">
            <RotateCcw size={13} /> 恢复默认
          </button>
        </Row>
        {authEnabled && (
          <Row title="退出登录" desc="退出后需要重新输入访问密码">
            <button
              onClick={() => {
                clearAuthToken();
                router.replace("/login");
              }}
              className="btn-outline h-8 px-3 text-[12px] text-up hover:text-up"
            >
              <LogOut size={13} /> 退出登录
            </button>
          </Row>
        )}
      </section>
    </div>
  );
}
