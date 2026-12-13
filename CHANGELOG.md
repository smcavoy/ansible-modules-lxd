# smcavoy\.lxd Release Notes

**Topics**

- <a href="#v0-4-0">v0\.4\.0</a>
    - <a href="#release-summary">Release Summary</a>
    - <a href="#minor-changes">Minor Changes</a>
    - <a href="#breaking-changes--porting-guide">Breaking Changes / Porting Guide</a>
    - <a href="#bugfixes">Bugfixes</a>
- <a href="#v0-3-2">v0\.3\.2</a>
    - <a href="#release-summary-1">Release Summary</a>
    - <a href="#breaking-changes--porting-guide-1">Breaking Changes / Porting Guide</a>
    - <a href="#bugfixes-1">Bugfixes</a>
- <a href="#v0-3-1">v0\.3\.1</a>
    - <a href="#release-summary-2">Release Summary</a>
    - <a href="#breaking-changes--porting-guide-2">Breaking Changes / Porting Guide</a>
    - <a href="#bugfixes-2">Bugfixes</a>
- <a href="#v0-3-0">v0\.3\.0</a>
    - <a href="#release-summary-3">Release Summary</a>
    - <a href="#minor-changes-1">Minor Changes</a>
    - <a href="#breaking-changes--porting-guide-3">Breaking Changes / Porting Guide</a>
    - <a href="#bugfixes-3">Bugfixes</a>
- <a href="#v0-2-0">v0\.2\.0</a>
    - <a href="#release-summary-4">Release Summary</a>
    - <a href="#breaking-changes--porting-guide-4">Breaking Changes / Porting Guide</a>
- <a href="#v0-1-3">v0\.1\.3</a>
    - <a href="#security-fixes">Security Fixes</a>
    - <a href="#bugfixes-4">Bugfixes</a>
- <a href="#v0-1-2">v0\.1\.2</a>
    - <a href="#release-summary-5">Release Summary</a>
    - <a href="#bugfixes-5">Bugfixes</a>
- <a href="#v0-1-1">v0\.1\.1</a>
    - <a href="#release-summary-6">Release Summary</a>
    - <a href="#security-fixes-1">Security Fixes</a>
    - <a href="#bugfixes-6">Bugfixes</a>
- <a href="#v0-1-0">v0\.1\.0</a>
    - <a href="#release-summary-7">Release Summary</a>
    - <a href="#bugfixes-7">Bugfixes</a>
    - <a href="#new-modules">New Modules</a>

<a id="v0-4-0"></a>
## v0\.4\.0

<a id="release-summary"></a>
### Release Summary

This release has one new feature and bug fixes\. The <code>class</code> option of lxd\_operation\_info takes a list\. A publish of an image from an instance converges after a failed alias step\. <code>timeout</code> now also limits the DNS lookup of the LXD host and the whole answer of a request\. No breaking change\.

<a id="minor-changes"></a>
### Minor Changes

* lxd\_operation\_info \- <code>class</code> takes a list of classes\, as <code>status</code> takes a list of statuses\. One class as a string works as before\.

<a id="breaking-changes--porting-guide"></a>
### Breaking Changes / Porting Guide

* None\.

<a id="bugfixes"></a>
### Bugfixes

* all modules \- <code>timeout</code> held for each socket read only\, so a server that sent a byte now and then could keep one request going for as long as it liked\, and the DNS lookup of the LXD host had no time limit at all\. The lookup and the whole answer of a request are now under <code>timeout</code> too\. A download into a file still ends only when no byte comes for <code>timeout</code> seconds\, so a large file on a slow link is not cut\.
* lxd\_image \- a publish from an instance whose alias step failed \(for example on an alias of another image\) could not converge\. The next run published again\, and LXD refused that with \"The image already exists\"\. The module now takes the image that LXD names\, and finishes its settings and aliases\.

<a id="v0-3-2"></a>
## v0\.3\.2

<a id="release-summary-1"></a>
### Release Summary

This release has bug fixes\. The snapshot and backup modules work with a restricted client certificate\, within the limits of LXD\. lxd\_instance keeps wait\_for within wait\_timeout\, check mode of lxd\_server\_config predicts the oidc\.issuer refusal of LXD 6\.10\.3\, a join with no time left no longer says that it sent a request\, and the User\-Agent has the version of the collection\. The integration tests run on LXD 6\.10\.3\. No breaking change\.

<a id="breaking-changes--porting-guide-1"></a>
### Breaking Changes / Porting Guide

* None\.

<a id="bugfixes-1"></a>
### Bugfixes

* lxd\_cluster \- when the join had no time left before <code>timeout</code>\, the error said that the connection broke after the <code>PUT</code> request was sent\, and that LXD could have applied the change\. The module sent nothing then\. The error now says that no time was left and that the request was not sent\.
* lxd\_instance \- with <code>wait\_for</code>\, a read of the instance state that started just before <code>wait\_timeout</code> could hold the task for up to three times <code>timeout</code> more\. Each read of the wait now shares its deadline\, so the task ends at most 10 seconds after <code>wait\_timeout</code>\. The pause between two reads also ends at the deadline\.
* lxd\_instance\_backup \- each <code>state</code> failed with a restricted client certificate \(an entry of the trust store with <code>restricted\=true</code>\)\. LXD 6\.10 refuses each direct read of an instance backup for such a certificate with HTTP 500 <code>No entitlements can be granted against entities of type \"instance\_backup\"</code>\, also for a backup that does not exist\, and the module read the backup first\. The module now reads the backup from the instance \(<code>recursion\=1</code>\) after that refusal\. <code>state\=present</code> creates the backup and a second run makes no change\, and <code>state\=absent</code> makes no change for a backup that does not exist\. LXD also refuses the delete of an instance backup to such a certificate\, and LXD 6\.10\.1 refuses the download\, so <code>state\=absent</code> on a backup that exists and a download to <code>dest</code> there fail with a message that names this limit\.
* lxd\_instance\_snapshot \- each <code>state</code> failed with a restricted client certificate \(an entry of the trust store with <code>restricted\=true</code>\)\. LXD 6\.10 refuses each direct read of an instance snapshot for such a certificate with HTTP 500 <code>No entitlements can be granted against entities of type \"instance\_snapshot\"</code>\, also for a snapshot that does not exist\, and the module read the snapshot first\. The module now reads the snapshot from the instance \(<code>recursion\=1</code>\) after that refusal\. <code>state\=present</code> creates the snapshot and a second run makes no change\, <code>state\=restored</code> restores it\, and <code>state\=absent</code> makes no change for a snapshot that does not exist\. LXD also refuses the delete and a change of the expiry of a snapshot to such a certificate\, so <code>state\=absent</code> on a snapshot that exists and another <code>expires\_at</code> on a snapshot that exists fail with a message that names this limit\, without a request that LXD refuses \([https\://github\.com/smcavoy/ansible\-modules\-lxd/issues/20](https\://github\.com/smcavoy/ansible\-modules\-lxd/issues/20)\)\.
* lxd\_server\_config \- in check mode\, a change or a removal of <code>oidc\.issuer</code> reported <code>changed</code> on LXD 6\.10\.3 while an OIDC identity existed\, although LXD refuses that change\. On a server with that refusal \(the API extension <code>oidc\_email\_verification\_claim</code>\)\, check mode now fails as the real run does\, and names the OIDC identities\.
* lxd\_storage\_volume\_backup \- each <code>state</code> failed with a restricted client certificate\. LXD 6\.10 refuses each read\, delete\, and download of a volume backup for such a certificate with HTTP 500 <code>No entitlements can be granted against entities of type \"storage\_volume\_backup\"</code>\, and lists no volume backup for it\. The module now sends the create after that refusal\, and takes the answer of LXD that the backup exists as no change\, so <code>state\=present</code> creates the backup and a second run makes no change\. In check mode the module cannot tell whether the backup exists\, so it predicts a create and warns\. <code>state\=absent</code> and a download to <code>dest</code> fail with a message that names the limit of LXD\.
* lxd\_storage\_volume\_snapshot \- each <code>state</code> failed with a restricted client certificate\. LXD 6\.10 refuses each direct read of a volume snapshot for such a certificate with HTTP 500 <code>No entitlements can be granted against entities of type \"storage\_volume\_snapshot\"</code>\, and the module read the snapshot first\. The module now finds the snapshot in the list of the custom volumes of the pool after that refusal\. <code>state\=present</code> creates the snapshot and a second run makes no change\, <code>state\=restored</code> restores it\, and <code>state\=absent</code> makes no change for a snapshot that does not exist\. LXD also refuses the delete and each change of a snapshot to such a certificate\, so <code>state\=absent</code> on a snapshot that exists and another <code>description</code> on a snapshot that exists fail with a message that names this limit\. That list does not hold the expiry of a snapshot\, so with such a certificate <code>expires\_at</code> on a snapshot that exists gives a warning and no change\, and the returned <code>snapshot</code> has no <code>expires\_at</code> \([https\://github\.com/smcavoy/ansible\-modules\-lxd/issues/21](https\://github\.com/smcavoy/ansible\-modules\-lxd/issues/21)\)\.
* the <code>User\-Agent</code> header of each request said <code>smcavoy\.lxd/0\.1\.0</code> in every release\. It now has the version of the collection\, and a unit test keeps it equal to the version in <code>galaxy\.yml</code>\.

<a id="v0-3-1"></a>
## v0\.3\.1

<a id="release-summary-2"></a>
### Release Summary

This release has bug fixes\: one failure message of lxd\_auth\_group\, the restart for a change of lxd\_instance and lxd\_instance\_device\, the join of lxd\_cluster\, and requests and waits against a server that stalls\. One fix is a breaking change\: a read that gets no answer for timeout seconds is not tried again\.

<a id="breaking-changes--porting-guide-2"></a>
### Breaking Changes / Porting Guide

* all modules \- a read \(<code>GET</code> or <code>HEAD</code>\) that gets no answer for <code>timeout</code> seconds is not tried again\, and neither is a download that gets no data for <code>timeout</code> seconds in the middle\. Before\, the read was tried up to three times\, each time with the whole <code>timeout</code>\, so a task passed when a later attempt worked\. Such a task now fails after <code>timeout</code> seconds with <code>Cannot reach LXD</code>\. Use <code>retries</code> on the task\, or a larger <code>timeout</code>\. With a <code>timeout</code> of less than 4 seconds\, a connection that breaks at once also gets fewer than three attempts\, because the pauses between them no longer fit\. This comes with the bug fix for a server that stalls\, see Bugfixes\.

<a id="bugfixes-2"></a>
### Bugfixes

* all modules \- a read \(<code>GET</code> or <code>HEAD</code>\) took up to three times <code>timeout</code> when the server accepted a connection and then sent no answer\, or when its packets were lost\: each of the three attempts of the read had its own <code>timeout</code>\, 363 seconds with <code>timeout\=120</code>\. The attempts of one request now share one deadline\, <code>timeout</code> seconds after the start of the request\. A new attempt gets the time that is left\, and at least 10 seconds when it starts in the last seconds\, so a request ends at <code>timeout</code>\, or up to 10 seconds later\. A connection that breaks at once still gets its three attempts\, and a write is still sent only once\. A large upload or download is not cut\: <code>timeout</code> is the longest silence of the connection\, as before\, and a download that breaks in the middle still starts again\.
* all modules \- the wait for an LXD operation ran up to 30 seconds past <code>timeout</code> when the server accepted a connection and then stalled the TLS handshake\, or sent no answer\. Each connect\, TLS handshake and read of the wait now gets the time that is left of <code>timeout</code>\, and at least 10 seconds for one attempt\, so the wait ends at <code>timeout</code>\, or up to 10 seconds later when an attempt starts in the last seconds\. The error is the same as before\. The wait still asks LXD in slices of up to 60 seconds\, and a slice now ends 5 seconds before the socket timeout of its request\.
* lxd\_auth\_group \- a permission <code>url</code> of a storage bucket with <code>target</code> got the wrong hint\. LXD finds no bucket for such a URL\, and for an entitlement other than <code>can\_view</code> it answers that the group cannot view the entity\. The module then said that the group needs the view of the project\, which was not the cause\. The failure message now says that a storage bucket has no cluster member and that <code>target</code> must go from the <code>url</code>\. It says the same when LXD answers <code>Failed finding entity ID</code> for such a URL\.
* lxd\_cluster \- with <code>state\=joined</code> and <code>server\_cert</code> or <code>server\_fingerprint</code>\, a join whose connection broke in the wait for the join operation took the whole <code>timeout</code> of the task\. The joined server presents the certificate of the cluster at once\, and each new connection of the wait failed the certificate check\. From the join request on\, the module now trusts two certificates on its connections to the server\, both by fingerprint \- the one that the server presented before\, which passed the checks of the task\, and the one of the cluster\, whose fingerprint is in the token\. It trusts no other certificate\, and the task still fails when the server presents another one\. The module still reads the result of the join on a connection that trusts only the cluster certificate\.
* lxd\_cluster \- with <code>state\=joined</code>\, a server that stalled each new connection after the join request held the task much longer than <code>timeout</code>\, 334 seconds with <code>timeout\=120</code> in a test\. The wait for the join ended at <code>timeout</code>\, and then each of the three attempts to read the cluster state had its own 60 seconds\. The join request\, the wait for its operation and that read now share one deadline\, <code>timeout</code> seconds after the start of the join request\. The wait still gets the whole <code>timeout</code>\. The read of the cluster state ends 10 seconds after that deadline at the latest\, so it always has at least 10 seconds\, and it still has up to 60 seconds after a join that took little time\. A connection that breaks at once still gets the same retries\. The module still reads the cluster state after every join\, and its errors are the same as before\.
* lxd\_cluster \- with <code>state\=joined</code>\, the module reads the certificate of the cluster from the addresses of the join token\. It asked one address after the other\, and each had its own time\, <code>timeout</code> seconds and 30 at most\. A token with addresses that accept no connection\, or accept one and then stall\, added that time for each of them\: 60 seconds before the join for two such addresses\, and 90 seconds until the task failed for three\. All addresses now share one deadline\, <code>timeout</code> seconds and 30 at most for the whole read\. The module still asks the addresses in the order of the token\, but it no longer waits for one address before it asks the next\: the next one starts after 1 second\, or at once when the one before it failed\. The first address that presents the certificate of the token is used\, so a member that answers gets the join although an address before it stalls\. A first address that answers is used as before\.
* lxd\_instance \- with <code>allow\_restart</code>\, the write to the stopped instance held the <code>volatile\.\*</code> keys that the module had read while the instance ran\. LXD keeps its own records in these keys and changes them at a stop\. So between the write and the start\, and for good when no start worked\, the stopped instance had <code>volatile\.last\_state\.power\: RUNNING</code> and the old <code>volatile\.\<nic\>\.host\_name</code>\, and it lost a key that LXD had set at the stop\. With that power record LXD starts the instance when the LXD daemon starts the next time\. The module now writes the <code>volatile\.\*</code> keys of a new read of the stopped instance\, and still writes a <code>volatile\.\*</code> key that the task itself changes\. No task must change\. lxd\_instance\_device did not have this defect\.
* lxd\_instance\, lxd\_instance\_device \- with <code>allow\_restart</code>\, a change that LXD accepted on the stopped instance and that then stopped the start left the instance stopped with the new configuration\. The module now writes the old configuration back\, starts the instance again\, and fails with the error of the start\, because the change is not made\. The message says that the change was taken back and whether the instance runs\. If the write of the old configuration or the second start fails too\, the message says which configuration the instance has and that it does not run\. The task failed before and fails now\; only the state of the instance after the failure is different\.
* lxd\_instance\_device \- when LXD cannot add\, change\, or remove a device while the instance runs and the task does not set <code>allow\_restart</code>\, the module returned only the error of LXD\. The failure message now names the device and says to set <code>allow\_restart</code>\, in the wording of <code>lxd\_instance</code>\, for example <code>LXD cannot apply device ipv while the instance runs\. Set allow\_restart\. LXD said\: \.\.\.</code>\. The error of LXD is still in the message\, at its end\.

<a id="v0-3-0"></a>
## v0\.3\.0

<a id="release-summary-3"></a>
### Release Summary

This release adds permissions by fields to lxd\_auth\_group\, gives two return values and two options a new name \(the old option names stay as aliases\)\, and has fixes from the reviews of the modules against LXD 6\.10\.2\. Six changes can break a task that runs with 0\.2\.0\: see the breaking changes\.

<a id="minor-changes-1"></a>
### Minor Changes

* lxd\_auth\_group \- a permission can name its entity with fields in place of <code>url</code>\: <code>name</code>\, <code>project</code>\, <code>pool</code>\, <code>volume\_type</code>\, <code>target</code>\, <code>fingerprint</code>\, <code>authentication\_method</code> and <code>identifier</code>\. The module knows the fields of the 20 entity types of LXD 6\.10\.2 that can get a permission\, makes the URL\, and encodes the names\. It fails before any change when a required field is absent\, when a field does not belong to the entity type\, or when the entity type can get no permission\. <code>project</code> has no default\. <code>url</code> is no longer required\, stays valid for every entity type\, and cannot be used together with a field in one permission\. Tasks that use <code>url</code> do not change\.
* lxd\_auth\_group \- when LXD refuses a permission because the group cannot view the project of the entity\, the failure message now adds a hint\: the group also needs a permission that lets it view the project\, for example <code>can\_view</code> on the project\.
* lxd\_auth\_identity \- option <code>type</code> \-\> <code>authentication\_method</code>\, which is the name of the field in LXD\. The old name <code>type</code> stays as an alias\, so no task must change\. The values <code>tls</code>\, <code>bearer</code> and <code>oidc</code> stay\. The key <code>type</code> of the returned <code>identity</code> is another field of LXD \(for example <code>Client certificate</code>\) and does not change\.
* lxd\_auth\_info \- option <code>identity\_type</code> \-\> <code>authentication\_method</code>\, the same name as in <code>lxd\_auth\_identity</code> and in LXD\. The old name <code>identity\_type</code> stays as an alias\, so no task must change\. The option keeps only the identities with this authentication method\.

<a id="breaking-changes--porting-guide-3"></a>
### Breaking Changes / Porting Guide

* lxd\_auth\_group \- return key <code>auth\_group</code> \-\> <code>group</code>\. The old key is gone\. The new name agrees with <code>groups</code> of <code>lxd\_auth\_info</code>\, with the sister modules \(<code>identity</code>\, <code>identity\_provider\_group</code>\) and with the LXD entity type <code>group</code>\. Change the task\: write <code>result\.group</code> where it reads <code>result\.auth\_group</code>\.
* lxd\_instance\, lxd\_instance\_device \- a fix that can fail a task\. Before\: with <code>allow\_restart</code>\, the module stopped an ephemeral instance for a change that needs a restart\, and LXD deleted the instance at the stop\. Now\: the module fails and does not stop an ephemeral instance\. Change the task\: create the ephemeral instance again with the new settings\, or make the change on an instance that is not ephemeral\.
* lxd\_instance\_device \- a fix that can fail a task\. Before\: with <code>allow\_restart</code>\, the module restarted the instance for each error of LXD with the word <code>running</code>\, <code>live</code> or <code>hotplug</code> in it\, also for an error that a restart cannot cure\. Now\: it restarts the instance only for the errors that lxd\_instance knows as \"needs a restart\"\, and fails with the error of LXD for each other error\. Change the task\: correct what the error of LXD names\. If the change does need a stopped instance\, stop the instance in a task before and start it after\.
* lxd\_instance\_device \- return key <code>instance</code> \-\> <code>instance\_name</code> \(the instance name\, a string\)\. The old key is gone\. In <code>lxd\_instance</code> and <code>lxd\_instance\_rebuild</code> the key <code>instance</code> is the instance object\, a dictionary\. Change the task\: write <code>result\.instance\_name</code> where it reads <code>result\.instance</code>\. The option <code>instance</code> does not change\.
* lxd\_network\_load\_balancer \- a fix that can fail a task\. Before\: <code>listen\_address</code> <code>0\.0\.0\.0</code> or <code>\:\:</code> passed\. LXD reads that address as a request to allocate a listen address\, so the load balancer got another address than the task named\, and the next run did not find it and made one more\. Now\: the module fails before any request\, as lxd\_network\_forward does\. Change the task\: give the listen address itself\.
* lxd\_trust\_certificate \- a fix that changes a run in check mode\. Before\: another <code>type</code> on an entry that exists predicted a change in check mode with no warning\, and a normal run then failed\, because LXD refuses the change \(<code>The certificate type cannot be changed</code>\)\. Now\: the module uses <code>type</code> only when it adds the entry\. On an existing entry it warns\, keeps the type\, and still applies the other options of the task\. Change the task\: give the type that the entry has\, or remove the entry and add it again with the new type\.

<a id="bugfixes-3"></a>
### Bugfixes

* lxd\_auth\_group \- a permission <code>url</code> whose entity name holds a reserved character now works\. LXD returns such a name with <code>\:</code>\, <code>\@</code>\, <code>\+</code> and <code>\=</code> not percent\-encoded\, and refuses a raw <code>\:</code> or a raw space in a request for an entity of a project\. Before\, a task with <code>\%3A</code>\, <code>\%40</code>\, <code>\%2B</code> or <code>\%3D</code> in the <code>url</code> reported a change on each run\, a raw <code>\:</code> or a raw space failed with HTTP 500\, and every later change of a group that held a permission on a name with <code>\:</code> failed\, because the module sent the URL back as LXD had returned it\. The module now compares the decoded names and sends each name percent\-encoded\. Such a task no longer reports <code>changed</code> on each run\, so a handler or a <code>when\: result\.changed</code> that depended on it no longer runs\. A <code>/</code> inside a name must still be written as <code>\%2F</code>\.
* lxd\_auth\_identity \- a second run of a task with <code>pending\=true</code> on an identity that still waits for its token no longer warns that <code>pending</code> applies only on create\. The warning now comes only when the identity no longer waits\.
* lxd\_auth\_identity \- the documentation now says that the return value <code>join\_token</code> is a secret\, and the example sets <code>no\_log</code> on the task\, as the other modules that return a token do\.
* lxd\_cluster \- <code>state\: joined</code> no longer fails a join that worked when the connection breaks in the wait for the join operation\. A server that joins a cluster drops connections and changes its certificate\. After such a break the module reads the cluster state again\: it reports the change when the server is a member with the name of the task\, and fails with the error of the join when it is not\. The read of the cluster state after a join now gets the same retries as the other reads\.
* lxd\_cluster\_link \- a run that confirms a pending <code>public</code> link with <code>fingerprint</code> now returns <code>pending</code>\, as the documentation says for each run with <code>state\=present</code>\. In check mode\, a run that confirms the link predicts <code>pending\=false</code>\.
* lxd\_image \- <code>public\: true</code> now works with a <code>project</code> that has <code>features\.images\=false</code>\. Such a project uses the images of the default project\, where LXD accepts a public image\. Before\, the module refused <code>public\: true</code> in every project other than <code>default</code>\. For a project with its own images the module still fails before any change\, as LXD refuses a public image there\.
* lxd\_image \- a task with a file source \(<code>source\.path</code>\, or <code>source\.metadata\_path</code> and <code>source\.rootfs\_path</code>\) now finishes an image that an earlier run uploaded and then left without its aliases\, for example when an alias of the task pointed to another image or the connection broke\. Before\, the next run uploaded the files again and LXD refused them \(\"Image with same fingerprint already exists\"\)\. The module now looks for the image by the SHA\-256 fingerprint of the files before it uploads them\, and only sets the missing settings and aliases\. When that image is a cached image of LXD\, the module uses it and warns\.
* lxd\_instance \- <code>allow\_restart</code> knew only two errors of LXD for a change that needs a restart\. It now knows the errors of LXD 6\.10\.2 for a virtual machine \(a config key outside the live\-update list\, CPU pinning\, more <code>limits\.memory</code> than at the start\, <code>limits\.memory</code> with huge pages\, no free PCIe port\) and for a device that cannot hot\-plug\, also in a container \(for example an <code>ipvlan</code> NIC\)\. Without <code>allow\_restart</code>\, the failure message names the key or the device and now ends with the error of LXD\.
* lxd\_instance\, lxd\_instance\_device \- with <code>allow\_restart</code>\, a change that LXD refused also on the stopped instance left the instance stopped\. The module now starts the instance again and fails with the error of LXD\. The failure message says whether the instance runs again\. When the change is written and only the start fails\, the message says so\.
* lxd\_storage\_pool \- a second run of the task that made a pool on a block device failed with \"Pool source cannot be changed when not in pending state\"\. LXD replaces <code>source</code> after the create \(the ZFS pool name\, the LVM volume group name\, or the UUID of the Btrfs file system\) and keeps the device path in <code>volatile\.initial\_source</code>\. The module now makes no change when the task names that device\. Another source still goes to LXD\, and LXD refuses it\.

<a id="v0-2-0"></a>
## v0\.2\.0

<a id="release-summary-4"></a>
### Release Summary

The option <code>trust\_token</code> of <code>lxd\_cluster\_link</code> has the new name <code>link\_token</code>\. This is the first version on Ansible Galaxy\. Tested against LXD 6\.10\.1\.

<a id="breaking-changes--porting-guide-4"></a>
### Breaking Changes / Porting Guide

* lxd\_cluster\_link \- the option <code>trust\_token</code> and the return value <code>trust\_token</code> have the new name <code>link\_token</code>\. The old name hid the connection option <code>trust\_token</code>\, which adds the client certificate to the trust store of the server\; that option now works in this module as in every other module\. Change <code>trust\_token</code> to <code>link\_token</code> in tasks that activate a link\, and <code>result\.trust\_token</code> to <code>result\.link\_token</code> where a task reads the token of a pending link\. A task that still gives only <code>trust\_token</code> makes a pending link and gets a warning \([https\://github\.com/smcavoy/ansible\-modules\-lxd/pull/2](https\://github\.com/smcavoy/ansible\-modules\-lxd/pull/2)\)\.

<a id="v0-1-3"></a>
## v0\.1\.3

<a id="security-fixes"></a>
### Security Fixes

* lxd\_server\_config\, lxd\_server\_info \- the modules now mask the password in the URL of <code>core\.proxy\_http</code> and <code>core\.proxy\_https</code> in the result and the diff\, for example <code>http\://user\:\*\*\*\*\*\*\*\*\@proxy\:3128</code>\. The user\, the host\, and the port stay\. <code>lxd\_server\_config</code> also names the password of the task to Ansible as a secret\, and still compares the real values\. Before\, the password was in the output\.

<a id="bugfixes-4"></a>
### Bugfixes

* lxd\_cluster \- a boolean <code>value</code> in <code>join\_config</code> now goes to LXD as <code>\"true\"</code> or <code>\"false\"</code>\. Before\, <code>true</code> went as <code>\"True\"</code> and <code>false</code> as an empty string\.
* lxd\_cluster\_group \- <code>state\=absent</code> on a group that is in use \(its <code>used\_by</code> is not empty\, for example a project with <code>restricted\.cluster\.groups</code> or an instance placed with <code>target\=\@group</code>\) now fails before any change\, and the message names the users\. Before\, the module removed the members of the group\, and then LXD 6\.10\.1 refused the delete with <code>Cluster group is currently in use</code>\.
* lxd\_instance \- <code>state\=restarted</code> on a frozen instance now restarts it\. Before\, the module only sent <code>unfreeze</code> and reported a restart that did not happen\. LXD 6\.10\.1 refuses the restart of a frozen instance\, so the module sends <code>unfreeze</code> and then <code>restart</code>\.
* lxd\_instance\_file\, lxd\_instance\_exec \- an error on the read of a path \(the <code>HEAD</code> request\, also for <code>creates</code> and <code>removes</code>\) now has the message of LXD\, for example <code>not a directory</code>\. Before\, the message was only <code>HTTP 500</code>\, because the answer to a <code>HEAD</code> has no body\. The client reads the error text with a <code>GET</code> of the same path\, and does not read a file for it\.
* lxd\_instance\_info \- <code>all\_projects</code> now works with <code>name</code>\: the module returns the instances of that name from all projects\. Before\, it returned only the instance of the default project\.
* lxd\_network\_forward \- the module now compares <code>config\.target\_address</code> in the canonical form that LXD stores \(<code>fd42\:\:10</code> for <code>FD42\:0\:\:0010</code>\)\. Before\, another spelling of the address reported a change on every run\.
* lxd\_network\_forward \- the module now refuses the unspecified address \(<code>0\.0\.0\.0</code> or <code>\:\:</code>\) before it sends a request\. As <code>listen\_address</code>\, LXD reads it as a request to allocate an address\, so the forward does not get the address of the task\. As <code>config\.target\_address</code> or the <code>target\_address</code> of a port\, LXD refuses it\.
* lxd\_storage\_volume\_info \- on a cluster\, <code>include\_state</code> now asks the member that holds each volume \(its <code>location</code>\) for the state\. Before\, the state request used the <code>target</code> of the task\, or no member\.
* lxd\_storage\_volume\_snapshot \- <code>target</code> on a server that is not a cluster now fails with <code>target is only valid on a clustered server</code>\, as in <code>lxd\_storage\_volume</code>\. Before\, LXD answered <code>Cluster member not found</code>\, which the module read as a snapshot that does not exist\.

<a id="v0-1-2"></a>
## v0\.1\.2

<a id="release-summary-5"></a>
### Release Summary

A bugfix release\. <code>lxd\_network</code> and <code>lxd\_storage\_pool</code> now fail on a network or a pool whose cluster create did not finish \(the status <code>Pending</code> or <code>Errored</code>\)\. Before\, they reported <code>ok</code> for an object that LXD cannot use\. Tested against LXD 6\.10\.1\.

<a id="bugfixes-5"></a>
### Bugfixes

* lxd\_network\, lxd\_storage\_pool \- a network or a pool whose cluster create did not finish now fails the task\. LXD 6\.10\.1 leaves such an object with the status <code>Pending</code> \(the create stopped after the member step\) or <code>Errored</code> \(the cluster step failed\)\, and cannot use it\. Before\, the modules reported <code>ok</code>\. The message names the status and the members\, and says to remove the object with <code>state\=absent</code> and run the task again\.

<a id="v0-1-1"></a>
## v0\.1\.1

<a id="release-summary-6"></a>
### Release Summary

A bugfix release\. It has the fixes of a code review and the fix for file writes on a full disk\. Two tasks that reported a change on every run now fail with a clear message\, because LXD cannot do what they ask\: <code>lxd\_instance\_file</code> for a directory that exists with another owner or mode\, and <code>lxd\_image</code> with <code>expires\_at\=\"\"</code> on an image that has an expiry date\. Tested against LXD 6\.10\.1\.

<a id="security-fixes-1"></a>
### Security Fixes

* lxd\_network\, lxd\_network\_info \- the modules now mask the BGP peer passwords \(<code>bgp\.peers\.\<name\>\.password</code>\) in the result and the diff\. Before\, the password was in the output of the task\.
* lxd\_storage\_pool\, lxd\_storage\_pool\_info \- the modules now mask the secrets of the remote storage drivers \(<code>alletra\.user\.password</code>\, <code>powerflex\.user\.password</code>\, <code>powerstore\.user\.password</code>\, <code>pure\.api\.token</code>\) in the result and the diff\.

<a id="bugfixes-6"></a>
### Bugfixes

* lxd\_auth\_group \- a permission URL of an entity in the default project without <code>\?project\=default</code> no longer reports a change on every run\.
* lxd\_auth\_identity\_token \- an expired token no longer counts as a token\. LXD 6\.10\.1 keeps the type of the identity after the expiry time\, so the module reported <code>ok</code> and the client stayed locked out\. The module now reads <code>expires\_at</code> and issues a new token\.
* lxd\_cluster\_member \- <code>evacuate\_mode\=auto</code> now sends no mode\, so that LXD chooses for each instance\. LXD 6\.10\.1 has no mode of that name and refused it when the member had an instance\.
* lxd\_cluster\_member \- the module now knows the automatic roles of LXD 6\.10\.1 \(<code>database\-voter</code>\, <code>database\-standby</code>\, <code>database\-leader</code>\)\. Before\, a task with <code>roles</code> reported a change on every run for a member with the role <code>database\-voter</code>\.
* lxd\_image \- <code>expires\_at\=\"\"</code> on an image with an expiry date now fails with a clear message\. LXD cannot remove the date\, and the module reported a change on every run\.
* lxd\_instance\_backup\, lxd\_storage\_volume\_backup\, lxd\_image\_export\, lxd\_instance\_file \- a download that the server cuts short is no longer taken as a complete file\. The client compares the size with <code>Content\-Length</code> and reads again\.
* lxd\_instance\_exec \- <code>removes</code> with an instance that does not exist now fails\. Before\, the task reported <code>ok</code> as if the path did not exist\.
* lxd\_instance\_file \- a link with a relative target is now idempotent\, and a new target replaces a link that exists\. Before\, the first reported a change on every run and the second failed with \"file exists\"\.
* lxd\_instance\_file \- a write on a full disk no longer leaves a wrong file behind without a word\. LXD 6\.10\.1 creates or empties the file before it writes\, and on a full btrfs pool it can answer a small write with success and store nothing\. The module now reads the file back after each write and fails when the content differs\. After a failed write it deletes a new file\, or tries to write the old content back and says whether that worked\.
* lxd\_instance\_file \- the module fails with a clear message when a directory exists with another owner or mode\. LXD cannot change them\, and the module reported a change on every run\. A mode with the setuid\, setgid or sticky bit is refused for the same reason\.
* lxd\_instance\_rebuild\, lxd\_instance\_device \- a frozen instance\, and an instance with the status <code>Ready</code>\, now count as running\. <code>force</code> and <code>allow\_restart</code> stop them as they stop a running instance\.
* lxd\_instance\_snapshot\, lxd\_storage\_volume\_snapshot \- <code>expires\_at\=\"\"</code> on a new snapshot now makes a snapshot that never expires\. Before\, LXD used <code>snapshots\.expiry</code> of the instance or the volume\, and a second run was necessary\.
* lxd\_network\, lxd\_storage\_pool \- a change of a member\-specific key on a cluster \(<code>member\_config</code>\) no longer removes the global config of the network or the pool\. LXD 6\.10\.1 replaces the whole config on a <code>PUT</code> with a target\, and the module sent only the member\-specific keys\.
* lxd\_network\_acl\, lxd\_network\_forward\, lxd\_network\_load\_balancer \- values that LXD stores in another form no longer report a change on every run\: spaces in the lists of addresses and ports\, and IP addresses that are not in the canonical form\. An upper\-case IPv6 <code>listen\_address</code> no longer fails on the second run\.
* lxd\_storage\_volume\_info \- <code>include\_state\=true</code> no longer fails on a pool that holds an image volume\. LXD has a state only for custom\, container and virtual\-machine volumes\. For other volumes <code>state</code> is null\.

<a id="v0-1-0"></a>
## v0\.1\.0

<a id="release-summary-7"></a>
### Release Summary

The first release of <code>smcavoy\.lxd</code>\: 63 modules for the LXD 6\.10 REST API\, with no Python dependency outside ansible\-core\. Tested against LXD 6\.10\.1 on standalone servers\, clusters\, linked clusters and MicroCloud \(OVN and Ceph\)\, on ansible\-core 2\.19 to 2\.22 and Python 3\.11 to 3\.13\.

<a id="bugfixes-7"></a>
### Bugfixes

* all modules \- <code>state\=absent</code> with a project that does not exist now fails and names the project\, instead of reporting the object as absent\. A missing parent object gives a warning\.
* all modules \- a connection error\, such as a wrong <code>server\_fingerprint</code>\, now shows its text and not a Python tuple\.
* all modules \- an LXD operation longer than 60 seconds no longer fails with <code>context deadline exceeded</code>\. The wait goes on until <code>timeout</code>\, also through short connection breaks\, and a timeout says that the operation can still run\.
* all modules \- check mode no longer uses up a one\-time <code>trust\_token</code>\.
* all modules \- the wait for an operation now goes on while LXD restarts\. Before\, the HTTP 500 that LXD sends during its shutdown \(<code>sql\: database is closed</code>\) failed the task at once\.
* all modules \- the wait for an operation now keeps to <code>timeout</code> when the connection to LXD hangs\. Before\, each read retry waited a full socket timeout\, so a 40 second timeout could run more than 2 minutes\.
* all modules \- when LXD no longer knows an operation after a connection break\, the error now says that the operation can have finished during the break and that its result is unknown\.
* all modules \- when two runs create the same object at the same time\, the second run no longer fails with <code>already exists</code>\. It reads the object again once and updates it if needed\.
* lxd\_instance\_backup\, lxd\_storage\_volume\_backup\, lxd\_image\_export\, lxd\_image \- backups and images are now streamed to and from disk in 1 MiB chunks\, not held whole in controller memory\. A download broken by a connection reset starts the file again\.
* lxd\_instance\_exec \- when LXD restarts or the connection breaks during the command\, the error now says that the command can still run in the instance\, or that it ran\, and that a new run of the task runs it again\. Before\, it said to run the task again\.
* lxd\_instance\_file \- <code>owner\_uid</code>\, <code>owner\_gid</code> and <code>mode</code> now keep the values of an existing path when the task does not set them\. Before\, a task that set only <code>content</code> changed the file to root and <code>0644</code>\.
* lxd\_instance\_file \- a file that root in the instance does not own and that gives no write to others \(for example <code>0600</code> owned by uid 1000\) can now be changed\. LXD refuses that overwrite with 403\, so the module deletes the file and writes it again\. The inode changes\, so hard links to the file break\.
* lxd\_instance\_file \- files are now streamed\. The file in the instance is read into a temporary file for the SHA\-256 compare\, and uploads \(of <code>src</code>\, and a write again for an owner or mode change\) stream from disk\, so a large file does not need controller memory\.

<a id="new-modules"></a>
### New Modules

* smcavoy\.lxd\.lxd\_auth\_group \- Manage LXD authorization groups\.
* smcavoy\.lxd\.lxd\_auth\_identity \- Manage LXD TLS\, bearer\, and OIDC identities\.
* smcavoy\.lxd\.lxd\_auth\_identity\_provider\_group \- Map identity provider groups to LXD groups\.
* smcavoy\.lxd\.lxd\_auth\_identity\_token \- Issue and revoke tokens of LXD bearer identities\.
* smcavoy\.lxd\.lxd\_auth\_info \- Read LXD access control\.
* smcavoy\.lxd\.lxd\_cluster \- Form an LXD cluster\, join it\, or remove a member\.
* smcavoy\.lxd\.lxd\_cluster\_certificate \- Replace the certificate of an LXD cluster\.
* smcavoy\.lxd\.lxd\_cluster\_group \- Manage LXD cluster groups\.
* smcavoy\.lxd\.lxd\_cluster\_join\_token \- Issue and revoke LXD cluster join tokens\.
* smcavoy\.lxd\.lxd\_cluster\_link \- Manage links between LXD clusters\.
* smcavoy\.lxd\.lxd\_cluster\_link\_info \- Read LXD cluster links\.
* smcavoy\.lxd\.lxd\_cluster\_member \- Manage LXD cluster members\.
* smcavoy\.lxd\.lxd\_cluster\_member\_info \- Read LXD cluster members\.
* smcavoy\.lxd\.lxd\_image \- Manage LXD images\.
* smcavoy\.lxd\.lxd\_image\_alias \- Manage LXD image aliases\.
* smcavoy\.lxd\.lxd\_image\_export \- Download an LXD image to the controller\.
* smcavoy\.lxd\.lxd\_image\_info \- Read LXD images\.
* smcavoy\.lxd\.lxd\_image\_registry \- Manage LXD image registries\.
* smcavoy\.lxd\.lxd\_image\_registry\_info \- Read LXD image registries\.
* smcavoy\.lxd\.lxd\_instance \- Manage LXD containers and virtual machines\.
* smcavoy\.lxd\.lxd\_instance\_backup \- Manage LXD instance backups\.
* smcavoy\.lxd\.lxd\_instance\_device \- Manage one device of an LXD instance\.
* smcavoy\.lxd\.lxd\_instance\_exec \- Run a command in an LXD instance\.
* smcavoy\.lxd\.lxd\_instance\_file \- Manage files\, directories\, and symlinks in LXD instances\.
* smcavoy\.lxd\.lxd\_instance\_info \- Read LXD instances\.
* smcavoy\.lxd\.lxd\_instance\_log\_info \- Read the log files of an LXD instance\.
* smcavoy\.lxd\.lxd\_instance\_metadata \- Manage the metadata and templates of an LXD instance\.
* smcavoy\.lxd\.lxd\_instance\_rebuild \- Rebuild the root disk of an LXD instance\.
* smcavoy\.lxd\.lxd\_instance\_snapshot \- Manage LXD instance snapshots\.
* smcavoy\.lxd\.lxd\_network \- Manage LXD networks\.
* smcavoy\.lxd\.lxd\_network\_acl \- Manage LXD network ACLs\.
* smcavoy\.lxd\.lxd\_network\_acl\_info \- Read LXD network ACLs\.
* smcavoy\.lxd\.lxd\_network\_allocation\_info \- Read the addresses that LXD networks use\.
* smcavoy\.lxd\.lxd\_network\_forward \- Manage LXD network forwards\.
* smcavoy\.lxd\.lxd\_network\_info \- Read LXD networks\.
* smcavoy\.lxd\.lxd\_network\_load\_balancer \- Manage LXD OVN load balancers\.
* smcavoy\.lxd\.lxd\_network\_load\_balancer\_pool \- Manage LXD OVN load balancer pools\.
* smcavoy\.lxd\.lxd\_network\_peer \- Manage peers between LXD OVN networks\.
* smcavoy\.lxd\.lxd\_network\_zone \- Manage LXD network zones\.
* smcavoy\.lxd\.lxd\_network\_zone\_record \- Manage records in LXD network zones\.
* smcavoy\.lxd\.lxd\_operation\_info \- Read LXD operations\.
* smcavoy\.lxd\.lxd\_placement\_group \- Manage LXD placement groups\.
* smcavoy\.lxd\.lxd\_profile \- Manage LXD profiles\.
* smcavoy\.lxd\.lxd\_profile\_info \- Read LXD profiles\.
* smcavoy\.lxd\.lxd\_project \- Manage LXD projects\.
* smcavoy\.lxd\.lxd\_project\_info \- Read LXD projects\.
* smcavoy\.lxd\.lxd\_replicator \- Manage LXD replicators\.
* smcavoy\.lxd\.lxd\_replicator\_info \- Read LXD replicators\.
* smcavoy\.lxd\.lxd\_replicator\_run \- Run an LXD replicator\.
* smcavoy\.lxd\.lxd\_server\_config \- Manage the LXD server config\.
* smcavoy\.lxd\.lxd\_server\_info \- Read LXD server information\.
* smcavoy\.lxd\.lxd\_storage\_bucket \- Manage LXD storage buckets\.
* smcavoy\.lxd\.lxd\_storage\_bucket\_key \- Manage access keys of LXD storage buckets\.
* smcavoy\.lxd\.lxd\_storage\_pool \- Manage LXD storage pools\.
* smcavoy\.lxd\.lxd\_storage\_pool\_info \- Read LXD storage pools\.
* smcavoy\.lxd\.lxd\_storage\_volume \- Manage LXD custom storage volumes\.
* smcavoy\.lxd\.lxd\_storage\_volume\_backup \- Manage backups of LXD custom storage volumes\.
* smcavoy\.lxd\.lxd\_storage\_volume\_info \- Read LXD storage volumes\.
* smcavoy\.lxd\.lxd\_storage\_volume\_snapshot \- Manage snapshots of LXD custom storage volumes\.
* smcavoy\.lxd\.lxd\_trust\_certificate \- Manage certificates in the LXD trust store\.
* smcavoy\.lxd\.lxd\_trust\_token \- Issue and revoke LXD trust tokens\.
* smcavoy\.lxd\.lxd\_warning \- Acknowledge or delete LXD warnings\.
* smcavoy\.lxd\.lxd\_warning\_info \- Read LXD warnings\.
