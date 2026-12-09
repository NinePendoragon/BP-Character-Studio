/* Build from an x64 Visual Studio developer prompt:
   cl /O1 /utf-8 /GS- launcher.c /link /subsystem:windows /entry:studio_start /out:BP-Character-Studio.exe kernel32.lib shell32.lib user32.lib
*/
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>

enum { PATH_CAP = 32768 };
static WCHAR script[PATH_CAP], powershell[PATH_CAP], command[PATH_CAP];
static STARTUPINFOW startup;
static PROCESS_INFORMATION process;

static void fail(const WCHAR *message)
{
    MessageBoxW(NULL, message, L"BP Character Studio", MB_ICONERROR | MB_OK);
    ExitProcess(1);
}

static void append(WCHAR *buffer, DWORD *used, const WCHAR *text)
{
    while (*text) {
        if (*used >= PATH_CAP - 1)
            fail(L"工具的安装路径过长。请将整个工具包移到较短的目录。");
        buffer[(*used)++] = *text++;
    }
    buffer[*used] = 0;
}

void studio_start(void)
{
    DWORD length = GetModuleFileNameW(NULL, script, PATH_CAP);
    DWORD used = 0;
    int argc = 0;
    WCHAR **args;
    if (!length || length >= PATH_CAP)
        fail(L"无法定位程序所在目录。");
    while (length && script[length - 1] != L'\\') --length;
    append(script, &length, L"export-character.ps1");
    DWORD attrs = GetFileAttributesW(script);
    if (attrs == INVALID_FILE_ATTRIBUTES || (attrs & FILE_ATTRIBUTE_DIRECTORY))
        fail(L"找不到 export-character.ps1。请完整解压工具包，再打开其中的 EXE。");

    length = GetSystemDirectoryW(powershell, PATH_CAP);
    if (!length || length >= PATH_CAP)
        fail(L"无法定位 Windows 系统目录。");
    append(powershell, &length, L"\\WindowsPowerShell\\v1.0\\powershell.exe");

    args = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!args) fail(L"无法读取启动参数。");
    if (argc > 2) fail(L"请一次选择一个角色存档 JSON。");
    if (!SetEnvironmentVariableW(L"BP_SAVE", argc == 2 ? args[1] : L""))
        fail(L"无法设置角色存档路径。");
    LocalFree(args);

    append(command, &used, L"\"");
    append(command, &used, powershell);
    append(command, &used, L"\" -NoProfile -STA -ExecutionPolicy Bypass -File \"");
    append(command, &used, script);
    append(command, &used, L"\" -Gui");
    startup.cb = sizeof(startup);
    if (!CreateProcessW(powershell, command, NULL, NULL, FALSE, CREATE_NO_WINDOW,
                        NULL, NULL, &startup, &process))
        fail(L"无法启动 Windows PowerShell。请确认系统已安装 Windows PowerShell 5.1。");
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    ExitProcess(0);
}
