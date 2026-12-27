"""Compare the current Electron/Accessor catalog to a packaged runtime.describe response.

This checks routing, not method behavior. The Electron integration test verifies real
host functions against the same catalog on both generations of the plugin host.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / 'frontend/gloom-app/packages/web/src'
DESKTOP = {'extensions', 'extensionViews', 'extensionGrants', 'genUi',
           'pluginUiBridge', 'pluginUiSampling', 'pluginUiAppTools'}
# Deliberate product removals are enumerated. A new unbound method must fail.
RETIRED = {
    'marketingTouch': {'query', 'report'},
    'highspeedCard': {'prepareTurn', 'getSnapshot', 'invalidateCard', 'getCurrentOwnerKey', 'healthy'},
    'usageStats': set('''getCodingPlanRegularTps getCodingPlanResetStatus requestCodingPlanResetOpportunity
                         useCodingPlanReset markCodingPlanResetHistoryRead'''.split()),
    'codingPlanSubscription': set('''getStaticTeamProducts getStartPlanPreview getManualClaimPlanPreviews
        claimManualPlan getBillingDiscount getRequestVerificationConfig getForceUpdateConfig queryStripeCards
        bindStripeCard unbindStripeCard payStripe checkPaypalSupport createPaypalSetupToken subscribePaypal
        getEnterprisePricing getEnterpriseBalance calculateEnterpriseOrder createEnterpriseOrder
        getEnterprisePendingOrders cancelEnterpriseOrder continueEnterpriseOrderPayment checkEnterpriseOrderStatus'''.split()),
}
NO_REDIRECT = {'getWebsiteSession', 'handleCallback', 'pollPendingOAuth'}


def declared(source, method):
    return bool(re.search(r'\b' + re.escape(method) + r'\s*(?:[:,(]|\})', source))


def check(runtime):
    def read(file):return (WEB / file).read_text()
    catalog=json.loads((ROOT / 'backend/natsum-electron/dist/service-catalog.json').read_text())
    proxy=read('natsum-full-service-proxy.ts')
    plans=read('natsum-local-services.ts')
    account=read('natsum-account.tsx')
    models=read('natsum-model-service.ts')
    prefs=read('natsum-preferences.ts')
    electron=(ROOT / 'backend/natsum-electron/host-registry.mjs').read_text()
    watcher=(ROOT / 'backend/natsum-core/src/file-watcher.mjs').read_text()
    def route(row, method):
        key=row['service']
        if method in RETIRED.get(key, ()):
            return 'retired_product'
        if key in DESKTOP:
            if row['slot'] in proxy and row['descriptor'] in electron:return 'desktop_port'
        elif key is None:
            if row['slot']=='windowProjectDirectory' and declared(proxy,method):return 'window_directory'
        elif key=='oauth':
            if declared(account,method):return 'no_oauth_redirect' if method in NO_REDIRECT else 'deeksuck_session'
        elif key in ('usageStats','codingPlanSubscription'):
            if declared(plans,method):return 'account_and_usage'
        elif key=='settings':
            if declared(prefs,method) and method in runtime.get('setting',()):return 'preferences'
        elif key=='modelSelection':
            if declared(models,method):return 'model_picker'
        elif key=='fileWatcher' and method=='disposeAll':
            if declared(watcher,method):return 'host_lifecycle'
        elif method in runtime.get(key, ()):
            return 'runtime_description'
        return 'unassigned'

    counts=Counter()
    by_slot={}
    missing=[]
    for row in catalog:
        slot=row['slot']
        if slot in by_slot or not row['members']:raise ValueError('Invalid catalog slot '+slot)
        methods={key:route(row,key) for key in row['members']}
        if len(methods)!=len(row['members']):raise ValueError('Duplicate method '+slot)
        by_slot[slot]=methods
        counts.update(methods.values())
        missing.extend(slot+'.'+key for key,owner in methods.items() if owner=='unassigned')
    return {'catalogSlots':len(by_slot),'catalogMembers':sum(counts.values()),
            'runtimeGroups':len(runtime),'runtimeDeclarations':sum(map(len,runtime.values())),
            'counts':dict(sorted(counts.items())), 'unassigned':missing,
            'scope':'Routing only. A declared method is not a verified end-to-end operation.',
            'bindings':by_slot}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('description',type=Path,help='runtime.describe from tests/natsum-mac-product.cjs')
    parser.add_argument('--out',type=Path)
    args=parser.parse_args()
    data=json.loads(args.description.read_text())
    if not isinstance(data,dict) or any(not isinstance(v,list) or any(not isinstance(s,str) for s in v)
                                       for v in data.values()):
        parser.error('Expected a service name to method list map')
    result=check(data)
    if args.out:
        args.out.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k!='bindings'},ensure_ascii=False))
    if result['unassigned']:raise SystemExit(1)
