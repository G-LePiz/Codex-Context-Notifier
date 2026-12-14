// Run inside the desktop's normal tool client so live status and pins come
// from the host that owns the chats. Only counts leave this function.
async function archiveIdleChats(tools, check, days = 30) {
  const cutoff = Math.floor(Date.now() / 1000) - days * 86400;
  const safeId = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
  let archived = 0;
  async function call(name, args) {
    const result = await tools["mcp__codex_app__" + name](args);
    if (result.isError) throw Error("Desktop tool failed");
    return JSON.parse(result.content[0].text);
  }
  function idle(t) {
    const status = typeof t?.status === "string" ? t.status : t?.status?.type;
    return t?.kind === "codex" && t.hostId === "local" &&
      ["idle", "notLoaded"].includes(status) && !t.activeFlags?.length && !t.status?.activeFlags?.length &&
      Number.isSafeInteger(t.updatedAt) && t.updatedAt > 0 && t.updatedAt <= cutoff;
  }
  async function allIdle(group) {
    for (const member of group) {
      if (!safeId.test(member)) throw Error("Invalid chat id");
      const {thread} = await call("read_thread", {threadId:member, hostId:"local", includeTurns:false});
      if (thread?.id !== member || !idle(thread)) return false;
    }
    return true;
  }
  async function members(id) {
    const result = await tools.exec_command({cmd: check + " " + id, max_output_tokens: 4096});
    if (result.exit_code !== 0) throw Error("Local eligibility check failed");
    return JSON.parse(result.output.trim());
  }
  try {
    const roots = new Set();
    let after = "";
    for (;;) {
      const batch = await members("after-" + after);
      if (!Array.isArray(batch) || batch.length > 50) throw Error("Invalid candidate page");
      for (const id of batch) {
        if (!safeId.test(id) || id <= after) throw Error("Invalid candidate cursor");
        roots.add(id);
        after = id;
      }
      if (batch.length < 50) break;
    }
    if (!roots.size) return {archived};
    const candidates = new Set();
    const cursors = new Set();
    let cursor;
    do {
      const page = await call("list_threads", {mode:"history", source:"codex", hostId:"local",
        archived:false, limit:50, ...(cursor ? {cursor} : {})});
      for (const t of page.threads) {
        if (roots.has(t.id) && idle(t)) candidates.add(t.id);
      }
      cursor = page.nextCursor;
      if (cursor && cursors.has(cursor)) throw Error("Repeated history cursor");
      cursors.add(cursor);
    } while (cursor && candidates.size < roots.size);
    for (const id of candidates) {
      const group = await members(id);
      if (!group?.includes(id)) continue;
      if (!await allIdle(group)) continue;
      const recent = await call("list_threads", {mode:"recent", limit:1});
      if (!Array.isArray(recent.pinnedThreads) || recent.unavailableHosts?.length ||
          recent.unavailableSources?.length) throw Error("Incomplete desktop status");
      if (recent.pinnedThreads.some(t => group.includes(t.id))) continue;
      // Recheck for work started while resolving desktop pins.
      if (!await allIdle(group)) continue;
      const fresh = await members(id);
      if (JSON.stringify(group) !== JSON.stringify(fresh)) continue;
      const result = await tools.mcp__codex_app__set_thread_archived({source:"codex",
        hostId:"local", threadId:id, archived:true});
      if (result.isError) throw Error("Archive failed");
      archived++;
    }
    return {archived};
  } catch {
    return {archived, incomplete:true};
  }
}
