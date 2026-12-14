const { readFileSync } = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const { test } = require("node:test");
const { randomUUID } = require("node:crypto");

const file = path.join(__dirname, "../plugins/context-notifier/hooks/archive-desktop.js");
const sweep = vm.runInNewContext(readFileSync(file, "utf8") + "\narchiveIdleChats");

test("desktop pins, live child work, fresh pins, disabled policy, unavailable state and pagination", async () => {
  const ids = Array.from({length: 8}, () => randomUUID());
  const [ok, pinned, parent, busyChild, currentWork, switchedOff, recent, newlyPinned] = ids;
  const old = Math.floor(Date.now()/1000) - 31*86400;
  const rows = ids.map(id => ({id, kind:"codex", hostId:"local", status:"notLoaded", updatedAt:old}));
  const archived = [], logs = [];
  let checked = 0;
  let unavailable = false;
  let simulateStart = false, turnStarted = false;
  const response = obj => ({content:[{type:"text", text:JSON.stringify(obj)}]});
  const tools = {
    async exec_command({cmd}) {
      const target = cmd.split(" ").pop();
      if (target.startsWith("log-")) logs.push(target);
      let value = [target];
      if (target === "after-") value = ids.filter(id => id !== busyChild).sort();
      if (target === parent) value = [parent,busyChild].sort();
      if (target === switchedOff && checked++ > 0) value = [];
      return {exit_code:0, output:JSON.stringify(value)};
    },
    async mcp__codex_app__list_threads(params) {
      if (params.mode === "recent" && simulateStart) turnStarted = true;
      if (params.mode === "history") return response(params.cursor ?
        {threads:rows.slice(3),nextCursor:null} : {threads:rows.slice(0,3),nextCursor:"next"});
      return response({pinnedThreads:[{id:pinned},{id:newlyPinned}],
        unavailableSources:[], unavailableHosts:unavailable ? ["local"] : []});
    },
    async mcp__codex_app__read_thread({threadId}) {
      const thread = {...rows.find(r => r.id === threadId)};
      thread.status = {type:[currentWork,busyChild].includes(threadId) ? "active" : "notLoaded"};
      if (threadId === ok && turnStarted) thread.status = "active";
      if (threadId === recent) thread.updatedAt = Math.floor(Date.now()/1000);
      return response({thread});
    },
    async mcp__codex_app__set_thread_archived({threadId, archived:flag, hostId}) {
      assert.equal(hostId, "local");
      assert.equal(flag, true);
      archived.push(threadId);
      return response({success:true});
    }
  };
  assert.equal((await sweep(tools,"guard")).archived,1);
  assert.deepEqual(archived,[ok]);
  assert.ok(logs[0].includes("ok." + ok));
  assert.ok(logs[0].includes("skip." + pinned));
  assert.ok(logs[0].includes("skip." + parent));
  simulateStart = true;
  assert.equal((await sweep(tools,"guard")).archived,0);
  assert.deepEqual(archived,[ok]);
  unavailable = true;
  assert.equal((await sweep(tools,"guard")).incomplete,true);
  assert.deepEqual(archived,[ok]);
});
