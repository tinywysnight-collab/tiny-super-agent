const params = Object.fromEntries(new URLSearchParams(location.search));
history.replaceState(null, "", location.pathname);
try {
  const response = await fetch("/api/mcp/callback", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Workspace-Request": "1" },
    body: JSON.stringify({ code: params.code, state: params.state }),
  });
  if (!response.ok) throw new Error();
  const { thread } = await response.json();
  location.replace(thread ? "/#thread/" + encodeURIComponent(thread) : "/#connections");
} catch {
  location.replace("/#connections");
}
