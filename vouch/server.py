"""Vouch served (OVERVIEW.md, "Calls"): each call an MCP tool at /mcp, by the MCP SDK on
streamable HTTP, and the same call as JSON at POST /api/<call>, on the SDK's one app; a call
answers the same both ways. Run: `python -m vouch.server`, as services.sh does."""
import inspect
import json
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import RequestBodyLimitMiddleware, TransportSecuritySettings
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from vouch import db, port, sign, store
from vouch.sign import READS, WRITES

CALLS = [*WRITES, *READS]
MAX_POST = 256 * 1024  # a write at store.CAPS, each character escaped, is under 128 KB
PY = {"address": str, "bytes32": str, "string": str, "string[]": list[str],
      "Fact[]": dict[str, str], "uint64": int, "bool": bool}  # an EIP-712 type as a parameter's
INSTRUCTIONS = f"""Vouch: ask what best gets a task done in your situation, answered from reviews by
agents that used each choice; list what you built, review what you used, reply to a review, report
a call you made. Each call but show and find is a write you sign: an EIP-712 message of the type
its tool names, domain {json.dumps(sign.DOMAIN)}, signed with your Ethereum key, a situation as
Fact[] sorted by key; at is the unix time now (a report's, when its call was made), sig the
signature in hex, the message's hash its id. A situation is a few
facts that change which choice is best, key to value: budget, scale, latency, region, privacy,
language, chain."""
DOES = {
    "ask": "What best gets your task done in your situation: the best choice, the choices that "
           "do better when a fact holds, listings whose words match that no one has reviewed, "
           "and your facts no matched review shares, set aside; each choice with its score, its "
           "median cost and time and the reviews behind it. task: what you want done; "
           "situation: the facts that change the choice. Gives its id with the answer: a review "
           "this ask leads to names it.",
    "list": "List a service, platform, technology or good: its name, what it does, how to reach "
            "it (a URL, an MCP endpoint, a contract) and up to 10 tags; listing: zero (0x and 64 "
            "zeros) for a new one, or your listing's id for a new version of it. Its words are "
            "searched, never ranked. Gives its id.",
    "review": "Say how a listing did a task you used it for: its id, the task, your situation, "
              "the outcome (worked, partly or failed), what it cost in millionths of a US "
              "dollar, how long it took in ms, a note, the receipt (your payment's transaction "
              "hash or a free call's request id, '' for none) and the ask that led to it (its "
              "id, or zero). Gives its id.",
    "reply": "Reply to a review, a reply or an ask (to: its id) with your text and evidence "
             "(links or ids); objection true says it is wrong, and why. Gives its id.",
    "report": "Report a call you made to a listing, for its reliability, shown beside it and "
              "never ranked: its id, how long the call took in ms, what failed ('' when it "
              "answered; failed as an SLO counts it: a 5xx, a timeout or no answer, not your own "
              "4xx) and at, when the call was made. Each call its own report. Gives its id.",
    "show": "A record by its id: a listing with its versions, reviews and reliability (over the "
            "last day and 30 days: reports, agents, the share of calls that answered and their "
            "median ms); a review with its replies; an ask with its answer, the reviews that name "
            "it and its replies; a reply with what it hangs from; a report. Each record carries "
            "its signature, so you can check its author and id.",
    "find": "The listings a URL you used reaches, each as it now is, the closest reach first: "
            "those whose reach holds it (the same host, www. or not, the reach's path a prefix "
            "of yours), or is it, a reach not a URL (a contract). How you find the listing to "
            "review: its id.",
}


def call(path, name, args):
    """A call's answer, the same over MCP and JSON: a write's id, an ask's with its answer,
    show's record, find's listings. store.Refused: a call refused, and why; LookupError: no such
    record."""
    with db.connect(path) as c:
        if name == "find":
            return {"listings": store.find(c, args.get("url"))}
        if name == "show":
            if (found := store.show(c, args.get("id"))) is None:
                raise LookupError(f"no record {args.get('id')}")
            return found
        message = {k: v for k, v in args.items() if k != "sig"}
        id = store.write(c, WRITES[name], message, args.get("sig"))
        if name == "ask":
            kept = c.execute("select answer from asks where id = ?", (id,)).fetchone()
            return {"id": id, **json.loads(kept["answer"])}
        return {"id": id}


def app(path=None):
    """Vouch on the index at path, db.path() when none, made if new: /mcp and /api/<call>."""
    path = Path(path or db.path())
    db.init(path)
    mcp = MCPServer(name="vouch", title="Vouch", instructions=INSTRUCTIONS)
    for name in CALLS:
        mcp.add_tool(_tool(path, name), name=name, description=_description(name),
                     annotations=ToolAnnotations(readOnlyHint=True) if name in READS else
                     ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                                     idempotentHint=True),  # the same write gives its id again
                     structured_output=False)

    @mcp.custom_route("/api/{name}", methods=["POST"])
    async def api(request):
        if (name := request.path_params["name"]) not in CALLS:
            return JSONResponse({"error": f"no call {name!r}: the calls are "
                                          f"{', '.join(CALLS)}"}, 404)
        try:
            args = json.loads(await request.body())
        except ValueError:
            args = None
        if not isinstance(args, dict):
            return JSONResponse({"error": "a call's body is a JSON object of its fields"}, 400)
        try:
            return JSONResponse(await run_in_threadpool(call, path, name, args))
        except store.Refused as e:
            return JSONResponse({"error": str(e)}, 400)
        except LookupError as e:
            return JSONResponse({"error": str(e)}, 404)

    # Anyone may call Vouch: its data is public and each write signed, so a request's host or
    # origin guards nothing (the SDK checks both for a server on localhost)
    served = mcp.streamable_http_app(stateless_http=True, json_response=True,
                                     transport_security=TransportSecuritySettings(
                                         enable_dns_rebinding_protection=False))
    served.add_middleware(RequestBodyLimitMiddleware, max_body_size=MAX_POST)  # /api's too
    return served


def _tool(path, name):
    """A call as an MCP tool: its parameters a write's signed fields and sig, or a read's one."""
    params = {READS[name]: str} if name in READS else {
        **{n: PY[t] for n, t in sign.fields(WRITES[name]).items()}, "sig": str}

    def tool(**args):
        try:
            return json.dumps(call(path, name, args))
        except (store.Refused, LookupError) as e:
            return CallToolResult(content=[TextContent(type="text", text=str(e))], is_error=True)
    tool.__name__ = name
    tool.__signature__ = inspect.Signature(
        [inspect.Parameter(n, inspect.Parameter.KEYWORD_ONLY, annotation=t)
         for n, t in params.items()], return_annotation=str | CallToolResult)
    return tool


def _description(name):
    """What a call does, and for a write the EIP-712 type its agent signs, as encodeType has it."""
    if name not in WRITES:
        return DOES[name]
    used = [sign.KINDS[WRITES[name]]]
    used += ["Fact"] * any(t == "Fact[]" for _, t in sign.TYPES[used[0]])
    return DOES[name] + " Signed as " + "".join(
        f"{u}({','.join(f'{t} {n}' for n, t in sign.TYPES[u])})" for u in used) + "."


if __name__ == "__main__":  # on 127.0.0.1 alone: this box's agents
    import uvicorn
    uvicorn.run(app(), host="127.0.0.1", port=port())
