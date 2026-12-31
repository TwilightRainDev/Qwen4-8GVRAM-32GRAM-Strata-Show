#Requires -Version 5.1
<#
  给当前账号开「锁定内存页」权限（SeLockMemoryPrivilege），让 Strata 的专家区能用 2MB 大页。
  不开的话引擎日志里会有这么一句：
    large pages refused for ... (GetLargePageMinimum=2097152, VirtualAlloc error 1314)
  1314 就是缺这项权限，只能退回 4KB 页。

  用法（管理员 PowerShell）：
    powershell -File .\enable-large-pages.ps1            # 授予
    powershell -File .\enable-large-pages.ps1 -CheckOnly # 只看语法和当前状态，不改
    powershell -File .\enable-large-pages.ps1 -Revoke    # 撤销

  改完要「注销再登录」或重启才生效；之后用 whoami /priv 应能看到 SeLockMemoryPrivilege。

  来源：Qwen4-8G-32G-Six-Modes 的 bench_suite/enable_large_pages.ps1（MIT），
  改写为简体中文并按本目录习惯调整，逻辑未改。
#>
param(
    [string]$Account = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name,
    [switch]$Revoke,
    [switch]$CheckOnly
)

$ErrorActionPreference = "Stop"

$csharp = @"
using System;
using System.Runtime.InteropServices;
using System.Security.Principal;

public static class LsaPrivilegeHelper {
    [StructLayout(LayoutKind.Sequential)]
    struct LSA_OBJECT_ATTRIBUTES {
        public int Length;
        public IntPtr RootDirectory;
        public IntPtr ObjectName;
        public uint Attributes;
        public IntPtr SecurityDescriptor;
        public IntPtr SecurityQualityOfService;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct LSA_UNICODE_STRING {
        public ushort Length;
        public ushort MaximumLength;
        public IntPtr Buffer;
    }

    [DllImport("advapi32.dll", SetLastError = true)]
    static extern uint LsaOpenPolicy(IntPtr SystemName, ref LSA_OBJECT_ATTRIBUTES ObjectAttributes, uint DesiredAccess, out IntPtr PolicyHandle);

    [DllImport("advapi32.dll", SetLastError = true)]
    static extern uint LsaAddAccountRights(IntPtr PolicyHandle, byte[] AccountSid, LSA_UNICODE_STRING[] UserRights, uint CountOfRights);

    [DllImport("advapi32.dll", SetLastError = true)]
    static extern uint LsaRemoveAccountRights(IntPtr PolicyHandle, byte[] AccountSid, [MarshalAs(UnmanagedType.Bool)] bool AllRights, LSA_UNICODE_STRING[] UserRights, uint CountOfRights);

    [DllImport("advapi32.dll")]
    static extern uint LsaClose(IntPtr ObjectHandle);

    [DllImport("advapi32.dll")]
    static extern uint LsaNtStatusToWinError(uint status);

    public static uint SetPrivilege(string accountName, string privilegeName, bool revoke) {
        var nt = new NTAccount(accountName);
        var sid = (SecurityIdentifier)nt.Translate(typeof(SecurityIdentifier));
        byte[] sidBytes = new byte[sid.BinaryLength];
        sid.GetBinaryForm(sidBytes, 0);

        var attr = new LSA_OBJECT_ATTRIBUTES();
        attr.Length = Marshal.SizeOf(typeof(LSA_OBJECT_ATTRIBUTES));
        IntPtr policy;
        // POLICY_CREATE_ACCOUNT (0x10) | POLICY_LOOKUP_NAMES (0x800)
        uint status = LsaOpenPolicy(IntPtr.Zero, ref attr, 0x00000810, out policy);
        if (status != 0) return LsaNtStatusToWinError(status);

        try {
            var ustr = new LSA_UNICODE_STRING();
            ustr.Buffer = Marshal.StringToHGlobalUni(privilegeName);
            ustr.Length = (ushort)(privilegeName.Length * 2);
            ustr.MaximumLength = (ushort)((privilegeName.Length + 1) * 2);
            try {
                var arr = new[] { ustr };
                status = revoke
                    ? LsaRemoveAccountRights(policy, sidBytes, false, arr, 1)
                    : LsaAddAccountRights(policy, sidBytes, arr, 1);
                return status == 0 ? 0 : LsaNtStatusToWinError(status);
            } finally {
                Marshal.FreeHGlobal(ustr.Buffer);
            }
        } finally {
            LsaClose(policy);
        }
    }
}
"@

Add-Type -TypeDefinition $csharp -Language CSharp

if ($CheckOnly) {
    Write-Output "语法和 C# P/Invoke 编译通过。目标账号：$Account"
    whoami /priv | Select-String "SeLockMemoryPrivilege"
    exit 0
}

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Error "请先用「以管理员身份运行」打开 PowerShell 再执行本脚本。"
    exit 1
}

$action = if ($Revoke) { "撤销" } else { "授予" }
Write-Output "正在给账号 [$Account] $action SeLockMemoryPrivilege……"
$err = [LsaPrivilegeHelper]::SetPrivilege($Account, "SeLockMemoryPrivilege", [bool]$Revoke)

if ($err -eq 0) {
    Write-Output "成功：已为 [$Account] $action SeLockMemoryPrivilege。"
    Write-Output "请「注销并重新登录 Windows」（或重启）使权限生效，之后用 whoami /priv 验证。"
} else {
    Write-Error "操作失败，Win32 错误码：$err"
    exit $err
}
