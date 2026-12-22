"""Watch the owning host while executing the unchanged accepted dispatch worker."""
import argparse,os,threading
def watch_host(pid):
    if os.name=='nt':
        import ctypes
        from ctypes import wintypes
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];kernel.OpenProcess.restype=wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD];kernel.WaitForSingleObject.restype=wintypes.DWORD
        kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        handle=kernel.OpenProcess(0x00100000,False,pid)
        if not handle:os._exit(75)
        try:
            while kernel.WaitForSingleObject(handle,200)==0x102:pass
        finally:kernel.CloseHandle(handle)
        os._exit(75)
    else:
        import time
        while os.getppid()==pid:time.sleep(.2)
        os._exit(75)
if __name__=='__main__':
    from pathlib import Path
    parser=argparse.ArgumentParser();parser.add_argument('--database',type=Path,required=True);parser.add_argument('--job',required=True);parser.add_argument('--host-pid',type=int,required=True);args=parser.parse_args()
    threading.Thread(target=watch_host,args=(args.host_pid,),daemon=True,name='dispatch-host-watch').start()
    from knowledge_graph.dispatch_worker import run_job
    run_job(args.database,args.job)
