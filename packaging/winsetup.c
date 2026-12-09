#define UNICODE
#define _UNICODE
#include <windows.h>
#include <stdio.h>
static BOOL extract(HINSTANCE app, int id, const wchar_t *path) {
    HRSRC r=FindResourceW(app,MAKEINTRESOURCEW(id),RT_RCDATA);
    if(!r) return FALSE;
    DWORD n=SizeofResource(app,r), count=0;
    HANDLE f=CreateFileW(path,GENERIC_WRITE,0,NULL,CREATE_ALWAYS,FILE_ATTRIBUTE_TEMPORARY,NULL);
    if(f==INVALID_HANDLE_VALUE) return FALSE;
    BOOL ok=WriteFile(f,LockResource(LoadResource(app,r)),n,&count,NULL); CloseHandle(f);
    return ok && count==n;
}
int WINAPI wWinMain(HINSTANCE app,HINSTANCE unused,LPWSTR args,int show) {
    wchar_t temp[MAX_PATH], dir[MAX_PATH], zip[MAX_PATH+24], script[MAX_PATH+24], cmd[MAX_PATH*3];
    if(!GetTempPathW(MAX_PATH,temp)||!GetTempFileNameW(temp,L"Nts",0,dir)) return 1;
    DeleteFileW(dir); if(!CreateDirectoryW(dir,NULL)) return 1;
    swprintf(zip,MAX_PATH+24,L"%ls\\payload.zip",dir); swprintf(script,MAX_PATH+24,L"%ls\\install.ps1",dir);
    DWORD result=1;
    if(extract(app,2,zip)&&extract(app,3,script)) {
        SetEnvironmentVariableW(L"NATSUM_SETUP_ZIP",zip);
        wchar_t system[MAX_PATH]; GetSystemDirectoryW(system,MAX_PATH);
        swprintf(cmd,MAX_PATH*3,L"\"%ls\\WindowsPowerShell\\v1.0\\powershell.exe\" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File \"%ls\"",system,script);
        PROCESS_INFORMATION pi={0}; STARTUPINFOW si={0};si.cb=sizeof(si);
        if(CreateProcessW(NULL,cmd,NULL,NULL,FALSE,CREATE_NO_WINDOW,NULL,NULL,&si,&pi)){
            WaitForSingleObject(pi.hProcess,INFINITE); GetExitCodeProcess(pi.hProcess,&result);CloseHandle(pi.hProcess);CloseHandle(pi.hThread);
        }
    }
    DeleteFileW(script);DeleteFileW(zip);RemoveDirectoryW(dir);
    MessageBoxW(NULL,result?L"Installation failed.":L"Natsum is installed in your Start menu. Requires WSL 2 with Python 3.11+.",L"Natsum",MB_OK|(result?MB_ICONERROR:MB_ICONINFORMATION));
    return (int)result;
}
