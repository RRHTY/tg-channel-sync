// HTTP 快照与 SSE 增量共用日志合并规则，保持 ID 去重、顺序与保留上限一致。
(() => {
  function mergeLogs(limit, ...groups) {
    const unique = [...new Map(groups.flat().map(item => [item.id, item])).values()];
    const server = unique.filter(item => typeof item.id === 'number').sort((a, b) => a.id - b.id);
    // Local notices have no server sequence; keep a small separate tail.
    const local = unique.filter(item => typeof item.id !== 'number').slice(-20);
    return [...server, ...local].slice(-(limit ?? Infinity));
  }
  window.TgcsLogList = { mergeLogs };
})();
