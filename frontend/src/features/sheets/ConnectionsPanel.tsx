import { useEffect, useState } from "react";
import { Check, PlugZap, Trash2 } from "lucide-react";
import { api, type Json } from "../../lib/api";
import Select from "../../components/ui/Select";

export function ConnectionsPanel({ onDone }: { onDone: () => void }) {
  const [connections, setConnections] = useState<Json | null>(null);
  const [draft, setDraft] = useState<Json | null>(null);
  const [key, setKey] = useState("");
  const [customModel, setCustomModel] = useState(false);
  const [models, setModels] = useState<string[]>([]);
  const [result, setResult] = useState<Json | null>(null);
  const [resultKind, setResultKind] = useState<"test" | "smoke" | null>(null);
  const [error, setError] = useState("");
  const [busyAction, setBusyAction] = useState<
    "test" | "smoke" | "save" | "activate" | "delete" | null
  >(null);
  const busy = busyAction !== null;
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  const refresh = async () => setConnections(await api("/connections"));
  useEffect(() => {
    void refresh().catch((e) => setError(String(e)));
  }, []);

  const providers =
    connections?.presets.filter((p: Json) => p.id !== "custom") ?? [];
  const preset = connections?.presets.find(
    (p: Json) => p.provider === draft?.provider,
  );
  const choices = [...new Set<string>([...(preset?.models ?? []), ...models])];
  const brandId = (provider: string) =>
    provider === "deepseek-official" ? "deepseek" : provider;
  const icon = (provider: string) =>
    ["google", "deepseek", "openai", "anthropic"].includes(
      brandId(provider),
    ) ? (
      <img
        className="provider-logo"
        src={"/app/providers/" + brandId(provider) + ".svg"}
        alt=""
      />
    ) : (
      <PlugZap size={22} />
    );

  function edit(source: Json, fresh = false) {
    const selected = connections?.presets.find(
      (p: Json) => p.provider === source.provider,
    );
    const count =
      connections?.profiles.filter((p: Json) => p.provider === source.provider)
        .length ?? 0;
    setDraft({
      ...Object.fromEntries(
        [
          "id",
          "name",
          "provider",
          "api_format",
          "base_url",
          "model",
          "api_key_env",
          "api_enabled",
        ]
          .filter((k) => source[k] !== undefined && !(fresh && k === "id"))
          .map((k) => [k, source[k]]),
      ),
      ...(fresh && count ? { name: source.name + " " + (count + 1) } : {}),
    });
    setCustomModel(!(selected?.models ?? []).includes(source.model));
    setKey("");
    setError("");
    setResult(null);
    setResultKind(null);
    setModels([]);
  }

  async function action(kind: "test" | "smoke" | "save") {
    if (!draft || busy) return;
    setBusyAction(kind);
    setError("");
    try {
      const values = await api("/connections/" + kind, "POST", {
        ...draft,
        ...(key ? { api_key: key } : {}),
        api_enabled: true,
      });
      if (kind === "save") {
        setKey("");
        setDraft(null);
        setResult(null);
        setResultKind(null);
        await refresh();
        onDone();
      } else {
        setResult(values);
        setResultKind(kind);
        if (Array.isArray(values.models)) {
          setModels(values.models);
        }
      }
    } catch (e) {
      setError(String(e));
    } finally {
      setBusyAction(null);
    }
  }

  async function activate(id: string) {
    setBusyAction("activate");
    setError("");
    setConfirmDeleteId(null);
    try {
      await api("/connections/activate", "POST", { id });
      await refresh();
      onDone();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusyAction(null);
    }
  }

  async function removeProfile(id: string) {
    setBusyAction("delete");
    setError("");
    try {
      await api("/connections/delete", "POST", { id });
      setConfirmDeleteId(null);
      await refresh();
      onDone();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusyAction(null);
    }
  }

  return (
    <div className="connection-panel">
      {!draft ? (
        <>
          <div className="provider-grid" aria-label="选择 API 供应商">
            {providers.map((p: Json) => (
              <button
                className="provider-card"
                key={p.id}
                onClick={() => edit(p, true)}
              >
                {icon(p.provider)}
                <strong>{p.name}</strong>
                <span>添加 API Key</span>
              </button>
            ))}
          </div>
          {!!connections?.profiles.length && (
            <section className="saved-connections">
              <h3>已保存的连接</h3>
              <div className="connection-list">
                {connections.profiles.map((p: Json) => (
                  <div className="connection-profile" key={p.id}>
                    <button
                      className="connection-profile-main"
                      onClick={() => edit(p)}
                    >
                      {icon(p.provider)}
                      <span>
                        <strong>{p.name}</strong>
                        <small>{p.model}</small>
                      </span>
                    </button>
                    <div className="connection-profile-actions">
                      {p.id === connections.active_id ? (
                        <span className="connection-active">
                          <Check size={13} />
                          使用中
                        </span>
                      ) : (
                        <button
                          type="button"
                          className="connection-activate"
                          disabled={busy || !p.key_configured}
                          onClick={() => void activate(p.id)}
                        >
                          启用
                        </button>
                      )}
                      {confirmDeleteId === p.id ? (
                        <>
                          <button
                            type="button"
                            className="connection-delete is-confirming"
                            disabled={busy}
                            onClick={() => void removeProfile(p.id)}
                          >
                            确认删除
                          </button>
                          <button
                            type="button"
                            className="connection-cancel-delete"
                            disabled={busy}
                            onClick={() => setConfirmDeleteId(null)}
                          >
                            取消
                          </button>
                        </>
                      ) : (
                        <button
                          type="button"
                          className="connection-delete"
                          disabled={busy}
                          aria-label={`删除连接 ${p.name}`}
                          title="删除此连接"
                          onClick={() => setConfirmDeleteId(p.id)}
                        >
                          <Trash2 size={14} aria-hidden="true" />
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </section>
          )}
          {connections && (
            <button
              className="text-link connection-custom"
              onClick={() =>
                edit(
                  connections.presets.find((p: Json) => p.id === "custom"),
                  true,
                )
              }
            >
              自定义兼容接口
            </button>
          )}
        </>
      ) : (
        <form
          className="form-stack connection-editor"
          onSubmit={(e) => {
            e.preventDefault();
            void action("save");
          }}
        >
          <button
            className="text-link"
            type="button"
            onClick={() => {
              setDraft(null);
              setError("");
            }}
          >
            返回连接列表
          </button>
          <div className="connection-provider-heading">
            {icon(draft.provider)}
            <h3>{preset?.name ?? draft.name}</h3>
          </div>
          <label>
            模型
            <Select
              aria-label="模型预设"
              value={customModel ? "custom" : draft.model}
              onValueChange={(value) => {
                if (value === "custom") setCustomModel(true);
                else {
                  setCustomModel(false);
                  setDraft({ ...draft, model: value });
                }
              }}
              options={[
                ...choices.map((id) => ({ value: id, label: id })),
                { value: "custom", label: "自定义模型 ID" },
              ]}
            />
          </label>
          {customModel && (
            <label>
              模型 ID
              <input
                required
                value={draft.model ?? ""}
                onChange={(e) => setDraft({ ...draft, model: e.target.value })}
              />
            </label>
          )}
          <label>
            API Key
            <input
              type="password"
              autoComplete="off"
              autoFocus
              value={key}
              placeholder={draft.id ? "留空保留已保存密钥" : "输入 API Key"}
              onChange={(e) => setKey(e.target.value)}
            />
          </label>
          <details
            className="advanced-settings"
            open={draft.provider === "custom" || undefined}
          >
            <summary>高级设置</summary>
            <div className="form-stack">
              <label>
                连接名称
                <input
                  value={draft.name ?? ""}
                  onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                />
              </label>
              <label>
                协议
                <Select
                  aria-label="模型连接协议"
                  value={draft.api_format}
                  onValueChange={(value) =>
                    setDraft({ ...draft, api_format: value })
                  }
                  options={[
                    { value: "gemini-interactions", label: "Gemini Interactions" },
                    { value: "openai-responses", label: "OpenAI Responses" },
                    { value: "chat-completions", label: "Chat Completions" },
                    { value: "anthropic-messages", label: "Anthropic Messages" },
                  ]}
                />
              </label>
              <label>
                API 地址
                <input
                  value={draft.base_url ?? ""}
                  onChange={(e) =>
                    setDraft({ ...draft, base_url: e.target.value })
                  }
                />
              </label>
              <label>
                密钥环境变量
                <input
                  value={draft.api_key_env ?? ""}
                  onChange={(e) =>
                    setDraft({ ...draft, api_key_env: e.target.value })
                  }
                />
              </label>
            </div>
          </details>
          {result && (
            <div
              className={
                "connection-result " +
                (result.ok
                  ? Array.isArray(result.models) &&
                    result.models.length > 0 &&
                    result.model_listed === false
                    ? "warning"
                    : "success"
                  : "failure")
              }
              role="status"
            >
              <strong>
                {result.ok
                  ? resultKind === "smoke"
                    ? "对话测试通过"
                    : Array.isArray(result.models) &&
                        result.models.length > 0 &&
                        result.model_listed === false
                      ? "端点可达，但需核对模型 ID"
                      : "连接正常"
                  : resultKind === "smoke"
                    ? "对话测试失败"
                    : "连接失败"}
              </strong>
              <p>
                {result.ok &&
                resultKind !== "smoke" &&
                Array.isArray(result.models) &&
                result.models.length > 0 &&
                result.model_listed === false
                  ? `接口已联通（返回 ${result.models.length} 个模型），但当前模型「${draft.model}」未出现在列表中；请核对模型 ID 或执行对话测试。`
                  : (result.message ??
                    (result.ok
                      ? `可读取 ${result.models?.length ?? 0} 个模型`
                      : result.error?.detail))}
              </p>
              <details>
                <summary>技术详情</summary>
                <pre>{JSON.stringify(result, null, 2)}</pre>
              </details>
            </div>
          )}
          <footer className="form-footer">
            <button
              type="button"
              disabled={busy}
              onClick={() => void action("test")}
            >
              {busyAction === "test" ? "检查中…" : "检查连接"}
            </button>
            <button
              type="button"
              disabled={busy || !draft.model}
              onClick={() => void action("smoke")}
              title="发送一次真实工具调用请求，验证对话与工具协议是否端到端可用"
            >
              {busyAction === "smoke" ? "测试中…" : "对话测试"}
            </button>
            <button
              className="primary"
              disabled={
                busy ||
                !draft.model ||
                (!draft.id && !key.trim() && !draft.api_key_env)
              }
            >
              {busyAction === "save" ? "保存中…" : "保存并使用"}
            </button>
          </footer>
        </form>
      )}
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
