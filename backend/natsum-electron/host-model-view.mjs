import {createNatsumModelService} from './dist/natsum-model-service.mjs';

/** Same pure model-view adapter as the Composer, with real account-bound HTTP. */
export function createNatsumHostModelView(request){
 if(typeof request!=='function')throw Error('Account-bound Natsum request owner required');
 const modelService=createNatsumModelService([]);
 return {async getView(input){
  const response=await request('models',{}),body=await response.json();
  if(!response.ok||!Array.isArray(body.value?.models))throw Object.assign(Error(body.error?.message??'Natsum model catalog unavailable'),{code:body.error?.code??'electron_host_models_unavailable'});
  modelService.updateModels(body.value.models);
  const settingsResponse=await request('settings',{}),settings=await settingsResponse.json();
  if(!settingsResponse.ok)throw Object.assign(Error(settings.error?.message??'Natsum settings unavailable'),{code:settings.error?.code});
  const selection=settings.value?.values?.['gloom.nativeModelSelection'];
  if(selection)modelService.modelSelectionService.applyNatsumSelection(selection);
  return modelService.modelSelectionService.getView(input);
 }};
}

