const limit = 5 * 1024 * 1024;
const reply = (status, body) => Response.json(body, { status });

export default {
  async fetch(request, env) {
    if (new URL(request.url).pathname !== "/feedback") return reply(404, {});
    if (request.method !== "POST") return reply(405, {});
    if (request.headers.get("content-type") !== "application/zip") return reply(415, {});
    const size = Number(request.headers.get("content-length"));
    if (!Number.isSafeInteger(size) || size < 4 || size > limit) return reply(413, {});
    const ip = request.headers.get("CF-Connecting-IP");
    if (!ip || !(await env.LIMITER.limit({ key: ip })).success) return reply(429, {});
    const repository = env.FEEDBACK_REPO || "";
    if (!/^[\w.-]+\/[\w.-]+$/.test(repository) || !env.GITHUB_TOKEN) return reply(503, {});
    const url = "https://api.github.com/repos/" + repository;
    const headers = { Authorization: "Bearer " + env.GITHUB_TOKEN, "User-Agent": "BP-Character-Studio", "Content-Type": "application/json" };
    try {
      const info = await fetch(url, { headers, redirect: "error" });
      if (!info.ok || (await info.json()).private !== true) return reply(503, {});
      const zip = new Uint8Array(await request.arrayBuffer());
      if (zip.length !== size || zip[0] !== 80 || zip[1] !== 75 || zip[2] !== 3 || zip[3] !== 4) return reply(400, {});
      let binary = "";
      for (let i = 0; i < zip.length; i += 32768) binary += String.fromCharCode(...zip.subarray(i, i + 32768));
      const id = crypto.randomUUID();
      const result = await fetch(url + "/contents/reports/" + id + ".zip", {
        method: "PUT", headers, redirect: "error",
        body: JSON.stringify({ message: "Feedback " + id, content: btoa(binary) })
      });
      if (result.status !== 201) return reply(503, {});
      return reply(201, { id });
    } catch {
      return reply(503, {});
    }
  }
};
