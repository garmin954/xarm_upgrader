# ruff: noqa: E501
"""Studio 安装脚本，仅供 ``studio.installer`` 导入。

脚本正文含超长行，E501 在本文件内关闭；单独成文件以免放宽整个模块的行宽
检查。脚本内容不应改动。
"""

from __future__ import annotations

#: 参数：$1 已上传到 /home/uf/.UFACTORY/ 的包路径，$2 = /home/uf/.UFACTORY/xarm。
INSTALL_SCRIPT = """#!/bin/bash
function install() {
    set +e
    echo "start install" >> /home/uf/install_studio.log
    # delete /tmp/linux
    rm -rf /tmp/linux
    # unpack
    set -e
    tar -xhf $1 -C /tmp
    tar -xhf /tmp/linux/xarm.tar.gz -C /tmp/linux
    set +e
    # delete package
    rm -f $1
    # check
    set -e

    unpack_path=/tmp/linux/xarm

    if [ ! -e "$unpack_path/software/python/bin/python" ] || [ ! -s "$unpack_path/software/python/bin/python" ]; then
        echo "python is not in package or is null" >> /home/uf/install_studio.log
        exit 1
    fi
    if [ ! -e "$unpack_path/software/xarmjedi/xarm_jedi.py" ] || [ ! -s "$unpack_path/software/xarmjedi/xarm_jedi.py" ]; then
        echo "xarm_jedi.py is not in package or is null" >> /home/uf/install_studio.log
        exit 1
    fi
    # if [ ! -e "$unpack_path/software/xarmparam/xarmparam.py" ] || [ ! -s "$unpack_path/software/xarmparam/xarmparam.py" ]; then
    #     echo "xarmparam.py is not in package or is null" >> /home/uf/install_studio.log
    #     exit 1
    # fi
    if [ ! -e "$unpack_path/software/xarmdaemon/xarmdaemon" ] || [ ! -s "$unpack_path/software/xarmdaemon/xarmdaemon" ]; then
        echo "xarmdaemon is not in package or is null" >> /home/uf/install_studio.log
        exit 1
    fi
    if [ ! -e "$unpack_path/software/xarmcore/xarmcore" ] || [ ! -s "$unpack_path/software/xarmcore/xarmcore" ]; then
        echo "xarmcore is not in package or is null" >> /home/uf/install_studio.log
        exit 1
    fi

    # update
    set +e
    for ele in `ls $unpack_path`
    do
        source=$unpack_path"/"$ele
        target=$2"/"$ele
        if [ "$ele" = "config" ]; then
            for cfg in `ls $source`
            do
                source2=$source"/"$cfg
                target2=$target"/"$cfg
                if [ -e $target2 ]; then
                    echo "$cfg is exist, delete" >> /home/uf/install_studio.log
                    rm -rf $target2
                fi
                echo "update $target2 from $source2" >> /home/uf/install_studio.log
                mv $source2 $target2
            done
        else
            if [ -e $target ]; then
                echo "$ele is exist, delete" >> /home/uf/install_studio.log
                rm -rf $target
            fi
            echo "update $target from $source" >> /home/uf/install_studio.log
            mv $source $target
        fi
    done
    set +e
    rm -rf /tmp/linux
}

source_path=$1
target_path=$2
echo "source_path=$source_path" > /home/uf/install_studio.log
echo "target_path=$target_path" >> /home/uf/install_studio.log
install $source_path $target_path
"""

__all__ = ["INSTALL_SCRIPT"]
