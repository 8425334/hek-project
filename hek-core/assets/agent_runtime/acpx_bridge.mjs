#!/usr/bin/env node
// HEK Core → acpx runtime bridge.
//
// The Python ACP driver launches this small Node process and exchanges
// newline-delimited JSON messages with it. The bridge owns the embedded
// acpx runtime so permission requests and elicitation forms can be forwarded
// back to Python (and then to the Desktop dialogs) instead of being handled by
// acpx's non-interactive CLI defaults.

import readline from "node:readline";
import { randomUUID } from "node:crypto";
import { pathToFileURL } from "node:url";

const runtimePath = process.argv[2];
if (!runtimePath) {
  process.stderr.write("acpx bridge requires the acpx runtime module path\n");
  process.exit(2);
}

// Keep stdout reserved for the JSON bridge protocol.
console.log = (...args) => console.error(...args);
console.info = (...args) => console.error(...args);

function send(message) {
  process.stdout.write(`${JSON.stringify(message)}\n`);
}

let requestSeq = 0;
const pending = new Map();

function askPython(type, payload, signal) {
  const id = `req-${++requestSeq}`;
  return new Promise((resolve) => {
    let settled = false;
    const finish = (value) => {
      if (settled) {
        return;
      }
      settled = true;
      pending.delete(id);
      signal?.removeEventListener("abort", onAbort);
      resolve(value);
    };
    const onAbort = () => finish(null);
    if (signal?.aborted) {
      finish(null);
      return;
    }
    pending.set(id, finish);
    signal?.addEventListener("abort", onAbort, { once: true });
    try {
      send({ type, id, ...payload });
    } catch {
      finish(null);
    }
  });
}

function stringMap(value) {
  const result = {};
  if (!value || typeof value !== "object") {
    return result;
  }
  for (const [key, raw] of Object.entries(value)) {
    if (raw === undefined || raw === null) {
      continue;
    }
    result[String(key)] = String(raw);
  }
  return result;
}

let activeRuntime = null;
let activeTurn = null;
let sessionId = "";
let currentPermissionMode = "approve-all";

const PERMISSION_MODES = new Set(["approve-all", "approve-reads", "deny-all"]);

function normalizePermissionMode(value) {
  const mode = String(value || "").trim();
  return PERMISSION_MODES.has(mode) ? mode : "approve-all";
}

function permissionOptions(request) {
  const raw = request?.raw ?? request ?? {};
  return Array.isArray(raw.options) ? raw.options : [];
}

function selectPermissionOutcome(request, kind) {
  const options = permissionOptions(request);
  const match = options.find((option) => {
    const optionKind = String(option?.kind ?? "").toLowerCase();
    const optionId = String(
      option?.optionId ?? option?.option_id ?? option?.id ?? "",
    ).toLowerCase();
    if (kind === "allow") {
      return (
        optionKind.startsWith("allow") ||
        ["allow_once", "allow_always", "allow", "approve"].includes(optionId)
      );
    }
    return (
      optionKind.startsWith("reject") ||
      ["deny", "reject", "reject_once", "reject_always", "cancel"].includes(optionId)
    );
  });
  if (match) {
    const optionId = String(
      match.optionId ?? match.option_id ?? match.id ?? "",
    );
    if (optionId) {
      return { outcome: "selected", optionId };
    }
  }
  return { outcome: "cancel" };
}

async function runTurn(config) {
  let runtime = null;
  try {
    const module = await import(pathToFileURL(runtimePath).href);
    const { createAcpRuntime, createAgentRegistry } = module;
    if (typeof createAcpRuntime !== "function" || typeof createAgentRegistry !== "function") {
      throw new Error("acpx runtime module does not expose createAcpRuntime/createAgentRegistry");
    }
    const agent = String(config.agent || "").trim();
    const argv = Array.isArray(config.argv) ? config.argv.map(String).filter(Boolean) : [];
    if (!agent || argv.length === 0) {
      throw new Error("invalid ACP agent configuration");
    }
    const cwd = String(config.cwd || process.cwd());
    const sessionEnv = stringMap(config.sessionEnv);
    const mcpEnv = stringMap(config.mcpEnv);
    const rawServer = config.mcpServer && typeof config.mcpServer === "object" ? config.mcpServer : {};
    const mcpServer = {
      name: String(rawServer.name || "hek"),
      command: String(rawServer.command || "hek"),
      args: Array.isArray(rawServer.args) ? rawServer.args.map(String) : ["mcp"],
      env: Object.entries(mcpEnv).map(([name, value]) => ({ name, value })),
    };
    const sessionOptions = {};
    if (config.model) {
      sessionOptions.model = String(config.model);
    }
    currentPermissionMode = normalizePermissionMode(config.permissionMode);
    const registry = createAgentRegistry({ overrides: { [agent]: argv } });
    const records = new Map();
    runtime = createAcpRuntime({
      cwd,
      agentProcessEnv: sessionEnv,
      sessionStore: {
        async load(recordId) {
          return records.get(recordId);
        },
        async save(record) {
          if (record && typeof record.acpxRecordId === "string") {
            records.set(record.acpxRecordId, record);
          }
        },
      },
      agentRegistry: registry,
      mcpServers: [mcpServer],
      // The turn callback below enforces the live permission mode so the
      // Desktop can change it while a turn is running.  approve-reads is the
      // safe fallback for read/search requests that the callback leaves to
      // the runtime policy.
      permissionMode: "approve-reads",
      nonInteractivePermissions: "deny",
      elicitationModes: ["form"],
      fs: true,
      terminal: false,
    });
    activeRuntime = runtime;

    const handle = await runtime.ensureSession({
      sessionKey: `hek-${randomUUID()}`,
      agent,
      mode: "oneshot",
      cwd,
      resumeSessionId: config.resumeSession ? String(config.resumeSession) : undefined,
      sessionOptions: Object.keys(sessionOptions).length > 0 ? sessionOptions : undefined,
    });
    sessionId = String(handle.backendSessionId || handle.agentSessionId || "");

    // The callback gets the first chance to decide every tool permission
    // request, so changing currentPermissionMode while the turn is running
    // takes effect for subsequent requests without restarting the agent.
    const operationPolicy = config.operationPolicy === true;
    const onPermissionRequest = async (request, context) => {
      const mode = currentPermissionMode;
      if (mode === "deny-all") {
        return selectPermissionOutcome(request, "reject");
      }
      const kind = String(
        request?.inferredKind ??
          request?.raw?.toolCall?.kind ??
          "",
      ).toLowerCase();
      if (!operationPolicy) {
        if (mode === "approve-all") {
          return selectPermissionOutcome(request, "allow");
        }
        if (kind === "read" || kind === "search") {
          return undefined;
        }
      }
      const response = await askPython(
        "permission_request",
        { request: request?.raw ?? request },
        context?.signal,
      );
      if (
        !response ||
        !response.decision ||
        typeof response.decision !== "object"
      ) {
        return { outcome: "cancel" };
      }
      return response.decision;
    };

    const onElicitation = async (request, context) => {
      const response = await askPython("elicitation_request", { request }, context?.signal);
      const answer = response?.response;
      if (!answer || typeof answer !== "object") {
        return { action: "cancel" };
      }
      if (answer.action === "accept") {
        const result = { action: "accept" };
        if (answer.content && typeof answer.content === "object") {
          result.content = answer.content;
        }
        return result;
      }
      if (answer.action === "decline") {
        return { action: "decline" };
      }
      return { action: "cancel" };
    };

    const turn = runtime.startTurn({
      handle,
      requestId: randomUUID(),
      mode: "prompt",
      text: String(config.prompt || ""),
      onPermissionRequest,
      onElicitation,
    });
    activeTurn = turn;
    for await (const event of turn.events) {
      send({ type: "event", event });
    }
    const result = await turn.result;
    activeTurn = null;
    try {
      await runtime.shutdown?.();
    } catch {}
    activeRuntime = null;
    send({ type: "result", result, sessionId });
  } catch (error) {
    activeTurn = null;
    activeRuntime = null;
    const code = typeof error?.code === "string" ? error.code : undefined;
    const message = error instanceof Error ? error.message || error.name : String(error);
    try {
      await runtime?.shutdown?.();
    } catch {}
    send({
      type: "result",
      result: {
        status: "failed",
        error: { message, ...(code ? { code } : {}) },
      },
      sessionId,
    });
  }
}

const reader = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
let started = false;

reader.on("line", (line) => {
  if (!line.trim()) {
    return;
  }
  let message;
  try {
    message = JSON.parse(line);
  } catch {
    return;
  }
  if (message.type === "start") {
    if (started) {
      return;
    }
    started = true;
    void runTurn(message);
    return;
  }
  if (message.type === "permission_response" || message.type === "elicitation_response") {
    const finish = pending.get(message.id);
    if (finish) {
      finish(message);
    }
    return;
  }
  if (message.type === "set_permission_mode") {
    currentPermissionMode = normalizePermissionMode(message.mode);
    return;
  }
  if (message.type === "cancel") {
    for (const finish of [...pending.values()]) {
      finish(null);
    }
    if (activeTurn) {
      activeTurn.cancel({ reason: "cancelled" }).catch(() => {});
    } else if (activeRuntime) {
      activeRuntime.shutdown?.().catch(() => {});
    }
  }
});

reader.on("close", () => {
  if (activeTurn) {
    activeTurn.cancel({ reason: "cancelled" }).catch(() => {});
  }
  process.exitCode = 0;
});
