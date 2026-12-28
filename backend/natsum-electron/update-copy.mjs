// Native Gloom update actions use the verified local installer.
const labels={
 "zh-CN":["安装更新","自动更新","退出后安装，系统可能需要确认。","任务仍在运行，退出后安装。","已下载 v{version}","退出后安装。","退出后安装"],
 "en-US":["Install update","Automatic updates","Install on quit. System approval may be required.","Tasks are running. Install when you quit?","Downloaded v{version}","Install after quitting.","Install on quit"],
 "es-ES":["Instalar actualización","Actualizaciones automáticas","Se instala al salir. El sistema puede pedir confirmación.","Hay tareas en curso. ¿Instalar al salir?","Se descargó v{version}","Instalar al salir.","Instalar al salir"],
 "hi-IN":["अपडेट इंस्टॉल करें","स्वचालित अपडेट","बंद करने पर इंस्टॉल करें। सिस्टम की अनुमति लग सकती है।","काम चल रहे हैं। बंद करने पर इंस्टॉल करें?","v{version} डाउनलोड हुआ","बंद करने पर इंस्टॉल करें।","बंद करने पर इंस्टॉल करें"],
 "id-ID":["Instal pembaruan","Pembaruan otomatis","Instal saat keluar. Izin sistem mungkin diperlukan.","Tugas berjalan. Instal saat keluar?","v{version} diunduh","Instal saat keluar.","Instal saat keluar"],
 "ja-JP":["更新をインストール","自動更新","終了時にインストールします。確認が必要な場合があります。","タスクを実行中です。終了時にインストールしますか？","v{version} をダウンロード済み","終了時にインストールします。","終了時にインストール"],
 "ko-KR":["업데이트 설치","자동 업데이트","종료 시 설치합니다. 시스템 승인이 필요할 수 있습니다.","작업이 실행 중입니다. 종료 시 설치할까요?","v{version} 다운로드 완료","종료 시 설치합니다.","종료 시 설치"],
 "pt-BR":["Instalar atualização","Atualizações automáticas","Instalar ao sair. O sistema pode pedir confirmação.","Há tarefas em execução. Instalar ao sair?","v{version} baixada","Instalar ao sair.","Instalar ao sair"],
 "ru-RU":["Установить обновление","Автообновление","Установка при выходе. Может потребоваться подтверждение.","Есть активные задачи. Установить при выходе?","Версия {version} загружена","Установить при выходе.","Установить при выходе"],
 "tr-TR":["Güncellemeyi yükle","Otomatik güncellemeler","Çıkışta yüklenir. Sistem onayı gerekebilir.","Görevler sürüyor. Çıkışta yüklensin mi?","v{version} indirildi","Çıkışta yüklenir.","Çıkışta yükle"],
};
export function updateLabels(locale,mac=false){
 const [install,auto,detail,running,downloaded,agent,defer]=labels[locale]??labels['en-US'];
 return {
  'updateDialog.restartToUpdate':install,'updateReady.confirm.ok':defer,
  'updateReady.confirm.title':downloaded,'updateReady.confirm.description':running,
  'updateReady.tooltip':downloaded,'update.toast.ready':downloaded,
  'desktopMenu.help.restartToUpdate':install+' ({version})',
  'updateDialog.autoDownloadAndInstall':auto,'settings.autoDownloadAndInstallUpdates':auto,
  'settings.autoDownloadAndInstallUpdatesDescription':mac?agent:detail,
 };
}
