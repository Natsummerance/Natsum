// 安装必须由系统接手。只替换 Gloom 里承诺“立即重启”的文案，保留原组件、按钮与本地化格式。
const labels={
 'zh-CN':['显示安装包','自动下载更新','后台下载并校验新版，安装时间由你决定。','任务仍在运行。请等任务结束后再安装。','已下载 v{version}','安装在“应用程序”中的 Natsum 还会在完全退出后定时更新。'],
 'en-US':['Show installer','Download updates automatically','Download and verify in the background. Choose when to install.','Tasks are running. Wait for them to finish before installing.','Downloaded v{version}','Copies in Applications also update on a schedule after Natsum fully quits.'],
 'es-ES':['Mostrar instalador','Descargar actualizaciones automáticamente','Descarga y verifica en segundo plano. Tú eliges cuándo instalar.','Espera a que terminen las tareas antes de instalar.','Se descargó v{version}','En Aplicaciones, Natsum también se actualiza de forma programada tras cerrarse por completo.'],
 'hi-IN':['इंस्टॉलर दिखाएँ','अपडेट अपने आप डाउनलोड करें','बैकग्राउंड में डाउनलोड और जाँच करें। इंस्टॉल करने का समय चुनें।','इंस्टॉल करने से पहले चालू काम पूरे होने दें।','v{version} डाउनलोड हुआ','Applications में Natsum पूरी तरह बंद होने पर तय समय पर अपडेट भी होता है।'],
 'id-ID':['Tampilkan penginstal','Unduh pembaruan otomatis','Unduh dan verifikasi di latar belakang. Pilih waktu penginstalan.','Tunggu tugas selesai sebelum menginstal.','v{version} diunduh','Di Applications, Natsum juga diperbarui sesuai jadwal setelah ditutup sepenuhnya.'],
 'ja-JP':['インストーラを表示','アップデートを自動ダウンロード','バックグラウンドでダウンロードと検証を行います。インストール時期を選べます。','実行中のタスクが完了してからインストールしてください。','v{version} をダウンロード済み','アプリケーションフォルダ内の Natsum は、完全終了後に定期更新も行います。'],
 'ko-KR':['설치 파일 보기','업데이트 자동 다운로드','백그라운드에서 다운로드하고 검증합니다. 설치할 시점을 선택하세요.','실행 중인 작업이 끝난 후 설치하세요.','v{version} 다운로드 완료','응용 프로그램 폴더의 Natsum은 완전히 종료된 후 예약 업데이트도 진행합니다.'],
 'pt-BR':['Mostrar instalador','Baixar atualizações automaticamente','Baixe e verifique em segundo plano. Escolha quando instalar.','Aguarde o fim das tarefas antes de instalar.','v{version} baixada','Em Aplicativos, o Natsum também recebe atualizações agendadas quando está fechado.'],
 'ru-RU':['Показать установщик','Загружать обновления автоматически','Фоновая загрузка и проверка. Выберите время установки.','Дождитесь завершения задач перед установкой.','Версия {version} загружена','В папке «Программы» Natsum также обновляется по расписанию после полного выхода.'],
 'tr-TR':['Yükleyiciyi göster','Güncellemeleri otomatik indir','Arka planda indir ve doğrula. Ne zaman kurulacağını seç.','Kurulumdan önce görevlerin bitmesini bekleyin.','v{version} indirildi','Uygulamalar klasöründeki Natsum tamamen kapandıktan sonra zamanlanmış güncellemeleri de alır.'],
};
export function updateLabels(locale,mac=false){
 const [reveal,auto,detail,running,downloaded,agent]=labels[locale]??labels['en-US'];
 return {
  'updateDialog.restartToUpdate':reveal,'updateReady.confirm.ok':reveal,
  'updateReady.confirm.title':downloaded,'updateReady.confirm.description':running,
  'updateReady.tooltip':downloaded,'update.toast.ready':downloaded,
  'desktopMenu.help.restartToUpdate':reveal+' ({version})',
  'updateDialog.autoDownloadAndInstall':auto,'settings.autoDownloadAndInstallUpdates':auto,
  'settings.autoDownloadAndInstallUpdatesDescription':mac?agent:detail,
 };
}
