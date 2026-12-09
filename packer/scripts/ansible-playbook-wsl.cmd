@echo off
rem ===========================================================================
rem ansible-playbook-wsl.cmd - Packer's ansible-playbook, on Windows, for the
rem Hyper-V build (packer\builds\hyperv\build.pkr.hcl, the ansible
rem provisioner's command).
rem
rem Ansible does not run on Windows: this hands every argument to
rem ansible-playbook-wsl.sh in WSL's default distribution, which runs the real
rem one (that script explains what it changes on the way).
rem
rem WSLENV lists the environment variables WSL passes in: Packer's and the
rem build's ANSIBLE_* settings (ansible-playbook-wsl.sh translates the paths).
rem ===========================================================================
setlocal
set "WSLENV=ANSIBLE_CONFIG:ANSIBLE_ROLES_PATH:ANSIBLE_BECOME_ASK_PASS:ANSIBLE_FORCE_COLOR:ANSIBLE_HOST_KEY_CHECKING:ANSIBLE_SCP_IF_SSH:%WSLENV%"
wsl.exe --cd "%~dp0." --exec bash ./ansible-playbook-wsl.sh %*
exit /b %ERRORLEVEL%
