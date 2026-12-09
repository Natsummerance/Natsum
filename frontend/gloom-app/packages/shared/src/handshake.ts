export interface HelloMessage {
  type: "gloom-hello";
  version: string;
  platform: string;
  arch: string;
  pid: number;
}

export interface HelloAckMessage {
  type: "gloom-hello-ack";
  version: string;
  clientId: string;
}
