# zte_unlocker
由于ZTE的FTTR ONT的系统在网页接口层面做了很严密的逻辑处理，导致传统的开启TELNET的工具及方法几乎都失效了

而且如果没有超级密码的情况下几乎无法对设备进行任何操作。

现提出一种新的方法，通过修改光猫的usercfg分区中的配置文件，从而完成对中兴ONT设备的TELNET的开启，并且直接提取超密。

#### 本项目工作原理： 

针对ZTE的FTTR ONT，通过TTL提取分区，以及从parameter tags分区中提取密钥，对usercfg分区进行解包及打包

**使用本项目之前，请确保你有一定的软硬件知识，知道TTL串口通信、UBoot的基本操作以及嵌入式Linux系统的基本引导方式和工作原理**

#### 开始之前：

你需要有：

一个串口TTL转USB的模块

![2](https://raw.githubusercontent.com/mitokohaku/zte_unlocker/refs/heads/main/image/2.png)

以及一个2.54x4的烧录夹

![1](https://raw.githubusercontent.com/mitokohaku/zte_unlocker/refs/heads/main/image/1.png)

并且将光猫拆开备用

#### 1、第一步：线路连接

在主板上寻找4个一组的2.54间距焊盘孔，这些一般是通孔，上面没有焊接任何的元件。

将烧录夹以如图所示的样子夹上去，确保探针和通孔接触良好。

![3](https://raw.githubusercontent.com/mitokohaku/zte_unlocker/refs/heads/main/image/3.png)

用万用表测量，一般情况下，左右两侧的孔是VCC和GND，中间两个是TX和RX

先找到GND（用表量一下一般是与usb或者板子上大面积的铺铜是通的），与串口模块的GND连接

然后中间tx和rx先与串口模块的TXD RXD随便连一下

串口模块插上电脑给模块打好驱动，此时电脑应该显示串口模块的COM口如下

![4](https://raw.githubusercontent.com/mitokohaku/zte_unlocker/refs/heads/main/image/4.png)

用SecureCRT或者putty等串口通信软件连接这个串口，波特率115200其他参数均默认，此时主板没通电，应该没有任何输出

接下来给光猫的板子通电，观察SecureCRT或者putty的输出框有没有一些信息输出，如果没有的话就给光猫的板子断电然后交换TXD RXD上的线再试

此时你就已经连接上了串口，这时给光猫断电，在窗口上按住回车或者ctrl c，给光猫通电

过一会儿会输出大量

`=> <INTERRUPT>`

`=>`

此时已经成功中断启动，进入uboot模式

此时关闭SecureCRT或者putty，释放串口等待下一步操作

#### 2、第二步：使用uboot_nand_dump.py工具dump出所需分区的内存

这里以G7615V2为例，文件里面有一个mtd.txt，这是G7615V2的mtd表，通过它，我们可以计算出来我们要提取的分区在哪个地址
我们要提取的分区是parameter tags以及usercfg这两个
那么我们使用

`python3 uboot_nand_dump.py /dev/ttyUSB0 0x500000 0x200000 parameter_tags.bin`

和

`python3 uboot_nand_dump.py /dev/ttyUSB0 0x900000 0x800000 usercfg.bin`

提取出对应的分区dump文件

（此处做一下说明，从串口dump闪存数据是一个很慢的过程，parameter_tags一般需要几十分钟，usercfg则需要两个多小时，如果手里有编程器建议还是直接用编程器读取nand，会更加快速直接）

如果你的机器默认nand read的内存地址不是0x88000000，那么你还需要加一个参数比如我想读到0x44000000那就加 `--load-addr 0x44000000`

#### 3、第三步：提取paramtag里的密钥

使用extract_paramtag_key.py工具，运行

`python3 extract_paramtag_key.py parameter_tags.bin`

从刚才导出的parameter_tags分区里提取出key

![5](https://raw.githubusercontent.com/mitokohaku/zte_unlocker/refs/heads/main/image/5.png)

这个key是后续解密usercfg里配置文件的关键

#### 4、第四步：解包usercfg

从这一步开始你需要使用Linux的机器操作或者在Windows电脑里安装WSL容器，这里可以使用新版的Debian或者Ubuntu

运行以下命令安装依赖

#### `pip install jefferson && apt install mtd-utils`

安装完成后运行

`python3 usercfg_tool.py extract usercfg.bin` 

对usercfg.bin进行解压，得到以下文件

![6](https://raw.githubusercontent.com/mitokohaku/zte_unlocker/refs/heads/main/image/6.png)

我们需要的光猫配置文件就在cfg文件夹里的db_user_cfg.xml

![7](https://raw.githubusercontent.com/mitokohaku/zte_unlocker/refs/heads/main/image/7.png)

它就静静的躺在那里

#### 5、第五步：读配置文件

将这个db_user_cfg.xml单独复制出来，使用[zxcfg工具](https://github.com/yuleniwo/zxcfg)对配置文件进行解密

`./zxcfg -i db_user_cfg.xml -o db_user_cfg.txt -k <你刚才从paramtag提取出来的密钥>`

![8](https://raw.githubusercontent.com/mitokohaku/zte_unlocker/refs/heads/main/image/8.png)

3个ok就代表数据已经被成功解包

此时你已经可以从db_user_cfg.txt文件里找超密了

![9](https://raw.githubusercontent.com/mitokohaku/zte_unlocker/refs/heads/main/image/9.png)

#### 6、第六步：修改配置文件

在刚刚解密出来的文件里找

`<Tbl name="TelnetCfg" RowCount="1">`

这一行，然后把如下内容覆盖到下面原本的Row上

```
<Row No="0">
<DM name="Wan_Enable" val="0"/>
<DM name="Lan_Enable" val="1"/>
<DM name="TS_Port" val="23"/>
<DM name="TSLan_Port" val="23"/>
<DM name="TS_UName" val="root"/>
<DM name="TS_UPwd" val="Zte521"/>
<DM name="TSLan_UName" val="root"/>
<DM name="TSLan_UPwd" val="Zte521"/>
<DM name="Max_Con_Num" val="99"/>
<DM name="ProcType" val="0"/>
<DM name="WanWebLinkToTS" val="0"/>
<DM name="ExitTime" val="999999"/>
<DM name="InitSecLvl" val="3"/>
<DM name="CPMode" val="0"/>
<DM name="SepMode" val="0"/>
<DM name="Forbidden" val="0"/>
<DM name="CloseServerTime" val="9999999"/>
<DM name="DSCPRemark" val="-1"/>
<DM name="VLanPrioRemark" val="-1"/>
<DM name="QueueNum" val="-1"/>
</Row>
```

这一步的目的是打开telnet，并设定telnet的用户名为root，密码为Zte521，InitSecLvl为3（root）

接下来找

`<DM name="TelnetWebEnable" val="0"/>`

将后面val="0"改成1

这一步是启用网页后台的telnet开关（原本的/cu.html?hidden=telnet方式进入telnet设定的开关）

然后你还可以改一些你想改的设定 or something 看你心情

之后使用[zxcfg工具](https://github.com/yuleniwo/zxcfg)将配置文件加密回去

先将db_user_cfg.xml该名为db_user_cfg.xml.orgi

运行

`./zxcfg -i db_user_cfg.txt -o db_user_cfg.xml -m 1 -t 2` -k <你刚才从paramtag提取出来的密钥>

将配置文件加密回去

#### 7、第七步：重新打包usercfg分区

将刚才加密好的db_user_cfg.xml替换回它原来的位置（你刚才解包的那个文件夹的cfg文件夹里那个）
然后运行

`python3 usercfg_tool.py pack usercfg_files usercfg_mod.bin`

完成后得到新的usercfg_mod.bin

#### 8、第八步：刷回

回到Windows，使用SecureCRT或者putty让光猫再次进入uboot模式并中断启动

修改电脑的IP地址为192.168.1.100，并且将对应网口的网线连接到光猫的lan4

在你usercfg_mod.bin同目录打开tftpd或者随便开一个tftpd然后把目录指向你刚才放usercfg_mod.bin的地方

在=>下运行

`tftpboot 0x88000000 usercfg_mod.bin`

等待文件传完，之后运行

`nand erase 0x900000 0x800000`

`nand write 0x88000000 0x900000 0x800000`

`reset`

**注意，0x900000 和 0x800000是我这个G7615V2的usercfg的位置和长度，你的猫可能不一样**

**如果你不是G7615V2具体值需要去网上搜你的光猫型号+mtd**

**通过找到的mtd分区表重新计算usercfg的位置**

**胡乱填写闪存偏移地址可能破坏光猫的文件系统，导致无法正常启动，请再三确认覆盖地址的正确性！！！**

至此，usercfg分区成功刷回，光猫重启后就可以通过telnet进入光猫的shell 用户名 root 密码 Zte521
