"""Use Deeksuck's existing aggregation for the local Natsum usage ledger."""
from urllib.parse import urlsplit,parse_qs
from deeksuck_vendor.usage import window,aggregate,summary
from omlx import ModelError

def site_usage(history,params,origin):
    path=urlsplit(params["path"])
    if path.path=="/api/keys":return {"items":[]}
    query=parse_qs(path.query)
    def number(key,default=None):
        try:return int(query[key][0]) if key in query else default
        except (TypeError,ValueError,IndexError) as error:raise ModelError(400,"invalid_usage_range","统计日期无效") from error
    try:start,end,zone=window(number("days",30),number("start_timestamp"),number("end_timestamp"),number("timezone",0))
    except Exception as error:
        if hasattr(error,"status"):raise ModelError(error.status,error.code,error.message) from error
        raise
    raw=history.call({"op":"usage"}) if history else []
    rows=[{"id":r["turn_id"],"created_at":int((r["started"] or 0)/1000),"model_name":r["model"],
        "type":2,"quota":0,"prompt_tokens":r["usage"].get("prompt_tokens",0),
        "completion_tokens":r["usage"].get("completion_tokens",0),"token_name":"本机","token_id":0}
        for r in raw if type(r["usage"].get("prompt_tokens")) in (int,float) and type(r["usage"].get("completion_tokens")) in (int,float)]
    if path.path=="/api/overview":
        return {"credits":{"balance":None,"total_spent":None,"gift_balance":None},"usage":summary(rows),
                "api_base_url":origin+"/v1","source":"local"}
    value=aggregate(rows,start,end,zone)
    value["source"]="local"
    value["unmeasured_requests"]=len(raw)-len(rows)
    return value

