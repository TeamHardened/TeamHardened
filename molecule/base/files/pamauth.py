#!/usr/bin/python3 -I
"""pamauth.py SERVICE USER: ask PAM, through the stack of SERVICE, whether
USER's password is the one read from stdin, as sudo or the console would,
and print PAM's answer: 0 accepted, 7 refused (PAM_AUTH_ERR, which a locked
account also gets).

verify.yml runs it as root against sudo's stack (no pam_rootok there, unlike
su's), so the password, pam_unix's nullok and pam_faillock are what decide.
"""
import ctypes
import ctypes.util
import sys
from ctypes import (CFUNCTYPE, POINTER, Structure, byref, c_char_p, c_int,
                    c_void_p, cast, sizeof)

libpam = ctypes.CDLL(ctypes.util.find_library("pam"))
libc = ctypes.CDLL(ctypes.util.find_library("c"))
libc.calloc.restype = c_void_p
libc.strdup.restype = c_void_p


class Message(Structure):
    _fields_ = [("msg_style", c_int), ("msg", c_char_p)]


class Response(Structure):
    _fields_ = [("resp", c_void_p), ("resp_retcode", c_int)]


CONVERSATION = CFUNCTYPE(c_int, c_int, POINTER(POINTER(Message)),
                         POINTER(POINTER(Response)), c_void_p)


class Conversation(Structure):
    _fields_ = [("conv", CONVERSATION), ("appdata_ptr", c_void_p)]


PASSWORD = sys.stdin.readline().rstrip("\n").encode()


def answer(count, messages, responses, _data):
    """Give the password to every prompt; PAM frees what is returned."""
    replies = cast(libc.calloc(count, sizeof(Response)), POINTER(Response))
    for i in range(count):
        if messages[i].contents.msg_style in (1, 2):  # PROMPT_ECHO_OFF, _ON
            replies[i].resp = libc.strdup(PASSWORD)
    responses[0] = replies
    return 0


callback = CONVERSATION(answer)
handle = c_void_p()
rc = libpam.pam_start(sys.argv[1].encode(), sys.argv[2].encode(),
                      byref(Conversation(callback, None)), byref(handle))
if rc == 0:
    rc = libpam.pam_authenticate(handle, 0)
libpam.pam_end(handle, rc)
print(rc)
