# itemCounter.py

import ctypes
import threading
from ctypes import wintypes

import comtypes
import comtypes.client
import logHandler
import wx
from comtypes import COMError

CF_HDROP = 15
SHELL_ID_LIST_FORMAT_NAME = "Shell IDList Array"
DRAG_QUERY_COUNT = 0xFFFFFFFF
LVM_GETSELECTEDCOUNT = 0x1032
SMTO_ABORTIFHUNG = 0x0002
SEND_MESSAGE_TIMEOUT_MS = 200
LIST_VIEW_CLASS_NAME = "SysListView32"
MAX_ANCESTOR_DEPTH = 16

# Private library instances keep these prototypes from clashing with
# declarations other add-ons make on the shared ctypes.windll objects.
_user32 = ctypes.WinDLL("user32")
_shell32 = ctypes.WinDLL("shell32")
_kernel32 = ctypes.WinDLL("kernel32")

_user32.OpenClipboard.argtypes = [wintypes.HWND]
_user32.OpenClipboard.restype = wintypes.BOOL
_user32.CloseClipboard.argtypes = []
_user32.CloseClipboard.restype = wintypes.BOOL
_user32.GetClipboardData.argtypes = [wintypes.UINT]
_user32.GetClipboardData.restype = ctypes.c_void_p
_user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
_user32.RegisterClipboardFormatW.restype = wintypes.UINT
_user32.GetParent.argtypes = [wintypes.HWND]
_user32.GetParent.restype = wintypes.HWND
_user32.SendMessageTimeoutW.argtypes = [
	wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
	wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)
]
_user32.SendMessageTimeoutW.restype = ctypes.c_size_t
_shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
_shell32.DragQueryFileW.restype = wintypes.UINT
_kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
_kernel32.GlobalLock.restype = ctypes.c_void_p
_kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
_kernel32.GlobalUnlock.restype = wintypes.BOOL
_kernel32.GlobalSize.argtypes = [ctypes.c_void_p]
_kernel32.GlobalSize.restype = ctypes.c_size_t


def _countShellIdList(idListHandle):
	if _kernel32.GlobalSize(idListHandle) < ctypes.sizeof(ctypes.c_uint):
		return 0
	lockedPointer = _kernel32.GlobalLock(idListHandle)
	if not lockedPointer:
		return 0
	try:
		# The first field of the CIDA structure is the item count
		return ctypes.c_uint.from_address(lockedPointer).value
	finally:
		_kernel32.GlobalUnlock(idListHandle)


def countClipboardItems():
	# Returns None while another application holds the clipboard, so the caller
	# can retry on a timer instead of blocking NVDA.
	if not _user32.OpenClipboard(None):
		return None
	try:
		dropHandle = _user32.GetClipboardData(CF_HDROP)
		if dropHandle:
			return int(_shell32.DragQueryFileW(dropHandle, DRAG_QUERY_COUNT, None, 0))
		idListFormat = _user32.RegisterClipboardFormatW(SHELL_ID_LIST_FORMAT_NAME)
		if not idListFormat:
			return 0
		idListHandle = _user32.GetClipboardData(idListFormat)
		if not idListHandle:
			return 0
		return _countShellIdList(idListHandle)
	finally:
		_user32.CloseClipboard()


def _countListViewSelection(windowHandle):
	result = ctypes.c_size_t(0)
	succeeded = _user32.SendMessageTimeoutW(
		windowHandle, LVM_GETSELECTEDCOUNT, 0, 0, SMTO_ABORTIFHUNG, SEND_MESSAGE_TIMEOUT_MS, ctypes.byref(result)
	)
	if not succeeded:
		return None
	return int(result.value)


def _collectAncestorHandles(windowHandle):
	handles = set()
	currentHandle = windowHandle
	for _ in range(MAX_ANCESTOR_DEPTH):
		if not currentHandle:
			break
		handles.add(currentHandle)
		currentHandle = _user32.GetParent(currentHandle)
	return handles


def _countExplorerSelection(windowHandle):
	ancestorHandles = _collectAncestorHandles(windowHandle)
	shellApplication = comtypes.client.CreateObject("Shell.Application", dynamic=True)
	shellWindows = shellApplication.Windows()
	for index in range(shellWindows.Count):
		try:
			shellWindow = shellWindows.Item(index)
			if shellWindow is None or int(shellWindow.HWND) not in ancestorHandles:
				continue
			return int(shellWindow.Document.SelectedItems().Count)
		except (COMError, AttributeError, TypeError, ValueError):
			continue
	return None


def _countSelectedItems(windowHandle, windowClassName):
	if not windowHandle:
		return None
	if windowClassName == LIST_VIEW_CLASS_NAME:
		return _countListViewSelection(windowHandle)
	return _countExplorerSelection(windowHandle)


def _runSelectionCount(windowHandle, windowClassName, onCounted):
	selectedCount = None
	# The Shell COM objects live and die inside this thread, which owns its
	# own COM apartment, so a busy Explorer can never stall NVDA itself.
	comtypes.CoInitialize()
	try:
		selectedCount = _countSelectedItems(windowHandle, windowClassName)
	except (COMError, OSError, AttributeError) as e:
		logHandler.log.debugWarning(f"uTalk: Selected item count failed: {e}")
	finally:
		comtypes.CoUninitialize()
	wx.CallAfter(onCounted, selectedCount)


def requestSelectedItemCount(windowHandle, windowClassName, onCounted):
	threading.Thread(
		target=_runSelectionCount,
		args=(windowHandle, windowClassName, onCounted),
		daemon=True
	).start()
