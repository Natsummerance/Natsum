"""Exact capability-only ports of the existing Electron Host repositories."""
ELECTRON_REPOSITORY_METHODS = frozenset({
    'automationRepository.getRun',
    'automationRepository.getModelSelectionForDispatch',
    'automationRepository.fixRunModelSelection',
    'automationRepository.markManualRunDispatched',
    'automationRepository.ensureRunClaimed',
    'automationRepository.markRunOutcome',
    'automationRepository.markRunDispatch',
    'automationRepository.touchManualClaim',
    'automationRepository.releaseManualClaim',
    'offPeakRepository.get',
    'offPeakRepository.markTerminal',
    'offPeakRepository.markRunning',
    'offPeakRepository.requeueForContinuation',
})

ELECTRON_WORKER_METHODS = ELECTRON_REPOSITORY_METHODS | frozenset({
    'project.findCreationReceipts', 'project.reserveFork',
    'modelSelection.getView', 'setting.get', 'setting.update',
})
ELECTRON_HOST_METHODS = ELECTRON_WORKER_METHODS | frozenset({
    'plugins.readUserOptions', 'account.getIdentity', 'appControl.command', 'sandbox.command',
    'browser.register','browser.poll','browser.respond','browser.unregister',
})
