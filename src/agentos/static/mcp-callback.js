const params = Object.fromEntries(new URLSearchParams(location.search));
history.replaceState(null, "", location.pathname);
const saved = sessionStorage.getItem("mcp_oauth_return");
sessionStorage.removeItem("mcp_oauth_return");
const fallback = saved && /^\/#[A-Za-z0-9_./%-]+$/.test(saved) ? saved : "/#settings";
try {
  if (!params.code || !params.state) throw new Error("cancelled");
  const response = await fetch("/api/mcp/callback", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Workspace-Request": "1" },
    body: JSON.stringify({ code: params.code, state: params.state }),
  });
  if (!response.ok) throw new Error();
  const { thread } = await response.json();
  location.replace(thread ? "/#thread/" + encodeURIComponent(thread) : "/#settings");
} catch {
  location.replace(fallback);
}
