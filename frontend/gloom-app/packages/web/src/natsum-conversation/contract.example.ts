import type {Session} from "./contract.js";
import {sessionRows} from "./index.js";

export function conversationExample(session:Session) {
  return sessionRows(session).filter(row=>row.kind==="subagent");
}
