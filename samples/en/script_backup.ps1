# Nightly backup
$src = 'D:\Data'
$dst = 'E:\Backup'
robocopy $src $dst /MIR /R:1 /W:1
