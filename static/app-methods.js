// 按功能装配 Vue methods；各分组通过 this 使用同一个应用状态。
(() => {
  const { uiMethods, configMethods, serverAndLogMethods, ruleAndMappingMethods, syncMethods, authMethods } = window.TgcsMethodGroups;
  window.TgcsAppMethods = {
    ...uiMethods,
    ...configMethods,
    ...serverAndLogMethods,
    ...ruleAndMappingMethods,
    ...syncMethods,
    ...authMethods,
  };
})();
