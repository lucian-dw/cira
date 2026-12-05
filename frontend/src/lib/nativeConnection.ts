/** Local desktop capability only. Never fall back to generic HTTP endpoints. */
export type SshConfig = {
  name: string;
  host: string;
  username: string;
  port: number;
  mode?: "compute" | "managed";
  enroll_key?: boolean;
};
export type ConnectionReceipt = {
  ok: boolean;
  operation_id?: number;
  message?: string;
};
export type ConnectionSnapshot = {
  profiles: Array<SshConfig & { id?: string; profile_id?: string }>;
  status: {
    phase?: string;
    message?: string;
    connected?: boolean;
    busy?: boolean;
    hostname?: string;
    mode?: string;
    profile_id?: string;
    executor?: string;
    setup_step?: number;
    setup_started_at?: number;
    checks?: Array<{
      id: string;
      label: string;
      status: string;
      detail?: string;
    }>;
  };
  workspace: { mode?: string; profile_id?: string };
  operation: {
    id: number;
    kind: string | null;
    busy: boolean;
    cancel_requested?: boolean;
    error?: string | null;
    result?: {
      ok?: boolean;
      fingerprint?: string;
      key_type?: string;
      known?: boolean;
      requires_confirmation?: boolean;
      message?: string;
    } | null;
  };
};
export type NativeConnection = {
  snapshot(): Promise<ConnectionSnapshot>;
  probe(config: SshConfig): Promise<ConnectionReceipt>;
  connect(
    config: SshConfig,
    password?: string,
    fingerprint?: string,
  ): Promise<ConnectionReceipt>;
  check(): Promise<ConnectionReceipt>;
  cancel(operationId: number): Promise<ConnectionReceipt>;
  useLocal(): Promise<ConnectionReceipt>;
};
export const nativeConnection = (): NativeConnection | undefined =>
  window.ciraNative?.connection;
