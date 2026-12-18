// While the app is a UI sketch, this answers the page's requests to the app's own routes from made-up data kept in the
// page, so the page is written once, against the routes the real app will serve. `sketch.js`, beside this file, names
// the routes and holds the data. Both files are deleted when the real routes take their place.
//
//   answerRoutes({
//     "GET /api/items": () => ({ items }),
//     "POST /api/items": ({ body }) => { const item = { id: String(nextId++), ...body }; items.push(item); return respond(201, item); },
//     "DELETE /api/items/{id}": ({ params }) => items.some((item) => item.id === params.id) ? respond(204) : respond(404, { detail: "no such item" }),
//   });
//
// A handler is given the path's `params`, the `query` (a URLSearchParams) and the request's parsed JSON `body`. What
// it returns is what the route answers with status 200; `respond(status, value)` answers another status. A request
// no route here matches goes to the app as usual.

const RESPONSE = Symbol("sketch response");

export function respond(status, value) {
  return { [RESPONSE]: true, status, value };
}

function escapeForRegExp(text) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function compileRoute(key, handler) {
  const [method, path] = key.trim().split(/\s+/);
  const names = [];
  const pattern = path
    .split(/(\{\w+\})/)
    .map((part) => {
      const parameter = /^\{(\w+)\}$/.exec(part);
      if (parameter === null) return escapeForRegExp(part);
      names.push(parameter[1]);
      return "([^/]+)";
    })
    .join("");
  return { method: method.toUpperCase(), path: new RegExp(`^${pattern}$`), names, handler };
}

export function answerRoutes(routes) {
  const table = Object.entries(routes).map(([key, handler]) => compileRoute(key, handler));
  const fetchFromTheApp = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const request = new Request(input, init);
    const url = new URL(request.url);
    if (url.origin !== location.origin) return fetchFromTheApp(request);
    for (const route of table) {
      const match = route.method === request.method ? route.path.exec(url.pathname) : null;
      if (match === null) continue;
      const params = Object.fromEntries(
        route.names.map((name, index) => [name, decodeURIComponent(match[index + 1])]),
      );
      const text = await request.text();
      const answer = await route.handler({
        params,
        query: url.searchParams,
        body: text === "" ? undefined : JSON.parse(text),
      });
      const { status, value } =
        answer !== null && typeof answer === "object" && answer[RESPONSE] === true
          ? answer
          : { status: 200, value: answer };
      if (value === undefined) return new Response(null, { status });
      return new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });
    }
    // The copy, not `input`: building it took the body of a Request passed in.
    return fetchFromTheApp(request);
  };
}
