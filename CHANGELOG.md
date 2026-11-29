# CHANGELOG

<!-- version list -->

## v0.21.0 (2026-11-29)

### Bug Fixes

- **cache**: Add the stale-entries hint when the invalidation opens the folders itself
  ([`34fa2da`](https://github.com/BuckanovNikita/cveta2/commit/34fa2dab52051d6c627ab1fd1144b8532a7536c4))

- **cache**: Clear the shared cache folders even when the cache settings cannot be read
  ([`d1db675`](https://github.com/BuckanovNikita/cveta2/commit/d1db675fde24082b9770bdb79ceca1f9ff3fc54e))

- **cache**: Harden the folder root creation, the stale hint and the quiet invalidation
  ([`cb316e2`](https://github.com/BuckanovNikita/cveta2/commit/cb316e28a0862a185d53cfc0fab067fb91fb4c70))

- **cache**: Name the folder path in the error that stops a strict invalidation
  ([`838bb25`](https://github.com/BuckanovNikita/cveta2/commit/838bb25c51a6df55b253435b7f3b442ff62a2e03))

- **cache**: Never follow a symlink planted below a shared cache folder
  ([`abbc8a6`](https://github.com/BuckanovNikita/cveta2/commit/abbc8a6bae2d2c8c7cb5477d5e4fd28707463d1b))

- **cache**: Read a shared cache folder file through the descriptor walk
  ([`1d161c7`](https://github.com/BuckanovNikita/cveta2/commit/1d161c700a69ab4d319d296a62617b933329d2eb))

- **cache**: Read, list and remove annotation entries through directory descriptors
  ([`74372f0`](https://github.com/BuckanovNikita/cveta2/commit/74372f0b1f9f94f836247eab13479e2d3b492ced))

- **cache**: Report a failed read of a shared cache folder as a read
  ([`2b23cc3`](https://github.com/BuckanovNikita/cveta2/commit/2b23cc31f1a5a1c2f63cec890759e7051d9560d7))

- **cache**: Report a failed read of an annotation entry as a read
  ([`f2ac16a`](https://github.com/BuckanovNikita/cveta2/commit/f2ac16a4432b6dda894c39fefa257e4034353370))

- **cache**: Stop a task-changing command when a folder's entries cannot be listed
  ([`7c502e2`](https://github.com/BuckanovNikita/cveta2/commit/7c502e2efc37bcfd9ff5e80b9146e3c12d87a13d))

- **cli**: Keep the pre-flight warning from stopping a command on a broken reference
  ([`9a8dc38`](https://github.com/BuckanovNikita/cveta2/commit/9a8dc38564f810d6669d126fa751ec5aac0f2f35))

- **config**: Attach personal files with empty legacy sections or an empty address
  ([`afa7ea5`](https://github.com/BuckanovNikita/cveta2/commit/afa7ea5a43487cb0406945c0dd58628b6a7863c9))

- **config**: Create no lock file for a global configuration that does not exist
  ([`292922a`](https://github.com/BuckanovNikita/cveta2/commit/292922ad8cc643630aa641d742b4a7a218526c49))

- **config**: Keep the lock of a read-only global file usable
  ([`cabad53`](https://github.com/BuckanovNikita/cveta2/commit/cabad5328bd540daa1e3808570adf005e3747622))

- **config**: Leave a personal file the strict reader refuses out of the cache-path cleanup
  ([`1a01522`](https://github.com/BuckanovNikita/cveta2/commit/1a0152290e9e032ef18c64fed1f58de61f5556b4))

- **config**: Make the migration backup durable and require a regular global file
  ([`ba6f7eb`](https://github.com/BuckanovNikita/cveta2/commit/ba6f7ebf3dd312783f93fa175cce6dc7b8c07bf2))

- **config**: Name a file a global configuration by its shape only
  ([`c7f0fdd`](https://github.com/BuckanovNikita/cveta2/commit/c7f0fdd75be67849b574d8c12364040857c7ee14))

- **config**: Name the migration backup without a content hash
  ([`cdd9709`](https://github.com/BuckanovNikita/cveta2/commit/cdd9709de0f0c6c721aba3e928c506632587111c))

- **config**: Never migrate a file shaped like a global configuration
  ([`76076e9`](https://github.com/BuckanovNikita/cveta2/commit/76076e92e22ee6caab924507b14767c35acb1b4b))

- **config**: Refuse old personal layouts on every Python API route
  ([`caa86c3`](https://github.com/BuckanovNikita/cveta2/commit/caa86c3706f3c85f0d4500f2385d808f3cff7eb5))

- **config**: Remove a new global file after a failed attach only while it is still the one created
  ([`512e998`](https://github.com/BuckanovNikita/cveta2/commit/512e998bac4f195899bc1a1684bb6dd01921704e))

- **config**: Say what to do with a lock only when the lock exists
  ([`8acf107`](https://github.com/BuckanovNikita/cveta2/commit/8acf1070a8dd0d905725897518857e53170af049))

- **config**: Treat a file as old only by its layout, not by odd keys
  ([`c288b0b`](https://github.com/BuckanovNikita/cveta2/commit/c288b0b92f469ee05c86995f05eabb903af14a46))

- **convert**: Apply the folder rules to a search directory written with .. or as a relative path
  ([`1e42648`](https://github.com/BuckanovNikita/cveta2/commit/1e4264891bc40af7bc79885f10b85508f92a05ad))

- **convert**: Never follow a link or stop on an unreadable directory in the folder searches
  ([`91ed905`](https://github.com/BuckanovNikita/cveta2/commit/91ed9053d5ced6a4895e1f9b0232e1aa7f943b73))

- **convert**: Never take an image from the output directory by its image_path
  ([`17d8d6b`](https://github.com/BuckanovNikita/cveta2/commit/17d8d6b3bed2701f98b53a796c64be3add5f1dfc))

- **convert**: Use image_path whenever shared cache folders are configured
  ([`bf2d501`](https://github.com/BuckanovNikita/cveta2/commit/bf2d5011e9660db2952414909129e30b8a7e9426))

- **convert**: Warn about an unreadable project directory and treat a renamed project as one
  ([`5456163`](https://github.com/BuckanovNikita/cveta2/commit/5456163e7fb62f825c8e9de91fdaa2aecd13f35f))

- **doctor**: Never follow a link in a shared cache folder nested in another cache root
  ([`4acbc64`](https://github.com/BuckanovNikita/cveta2/commit/4acbc64bf0298490b1c253e0d5a40993a70aac5b))

- **doctor**: Stop the shared cache folder walk at a depth limit
  ([`9507242`](https://github.com/BuckanovNikita/cveta2/commit/9507242d66330d0c34050de636cb17b121ab6dc9))

- **doctor**: Walk a shared cache folder by descriptors
  ([`f05fae5`](https://github.com/BuckanovNikita/cveta2/commit/f05fae5ba174edfb66dbfdbd64839c6f23e2216b))

- **fetch**: Name in image_path only a file this user can read
  ([`ecdeb9d`](https://github.com/BuckanovNikita/cveta2/commit/ecdeb9db7d3e844482f437c9d083996dfd44ecd8))

- **fetch**: Stop when images are meant for the shared cache folders and none is configured
  ([`b3b52bf`](https://github.com/BuckanovNikita/cveta2/commit/b3b52bfad2b412aab507dd3a7ea0472820b652e0))

- **images**: Count an image another writer saved first as present, and stop asking S3 once no
  folder can take it
  ([`6699201`](https://github.com/BuckanovNikita/cveta2/commit/669920147b88c8077c8c823ed7f0ff70285f4f43))

- **images**: Never copy or count an image through a level swapped for a link
  ([`749e84c`](https://github.com/BuckanovNikita/cveta2/commit/749e84c85af53b628dbf90ce0930ce5a81874c82))

- **images**: Treat an image only unreadable copies hold as absent
  ([`c7190d3`](https://github.com/BuckanovNikita/cveta2/commit/c7190d36dfb74987189c6ae68bd4a9f074bc7c45))

- **setup**: Check shared cache folder roots before anything is written
  ([`9c3e2e0`](https://github.com/BuckanovNikita/cveta2/commit/9c3e2e013fa6706b7f04aa6dceaa1aecf426546a))

- **setup**: Name --project in the separate command for a per-project option
  ([`91b7134`](https://github.com/BuckanovNikita/cveta2/commit/91b71341e6719dfaadce002b6a2162ba00d9b13b))

- **setup**: Name a separate command that setup accepts when refusing an option with --from-cvat
  ([`b08a444`](https://github.com/BuckanovNikita/cveta2/commit/b08a444e9c7beb6dcb9926787951e769efbcd76d))

- **setup**: Refuse a personal cache option with --from-cvat by its own rule when folders are set
  ([`5073fbc`](https://github.com/BuckanovNikita/cveta2/commit/5073fbcfdf3ad6e5526037877473cfd1ef7f9c7d))

- **setup**: Report a cache folder parent that cannot be used as a typed error
  ([`a537979`](https://github.com/BuckanovNikita/cveta2/commit/a5379799e94dd5b557a3468f00d85ee2b813a1e3))

- **setup**: Treat an empty --global-config as no path for --from-cvat
  ([`825cfaf`](https://github.com/BuckanovNikita/cveta2/commit/825cfaf155b4928d2950926a54c5133190ea78f4))

### Documentation

- Bring the cache pages in line with the code after the final review
  ([`8fc05a9`](https://github.com/BuckanovNikita/cveta2/commit/8fc05a9b86fb2d8ef30d9e4143a30197ffba088a))

- Bring the command and configuration pages in line with the code after the final review
  ([`e55b822`](https://github.com/BuckanovNikita/cveta2/commit/e55b8225ad4e1ffa7e627a08f12d1dfdf9978230))

- Move issue tracking to GitHub
  ([`4d540d2`](https://github.com/BuckanovNikita/cveta2/commit/4d540d2b5b036d714d7476229f2c537c4d0de1df))

- **cache**: Bring the ADR and the cache guide in line with the folder guards
  ([`66fa2ba`](https://github.com/BuckanovNikita/cveta2/commit/66fa2bad5b28a94708fdfb5b87ac7fbc13b29df7))

- **cache**: Document shared cache folders in the guides
  ([`d85f530`](https://github.com/BuckanovNikita/cveta2/commit/d85f53029ac82fc3bb576e103c877daf3d76658e))

- **cache**: Quote the read-only and cleanup warnings as the code prints them
  ([`544f9db`](https://github.com/BuckanovNikita/cveta2/commit/544f9db478ee0dbd2840e23b169e7a275750c737))

- **cache**: Record the shared cache folder in the glossary and ADRs
  ([`56ac3f2`](https://github.com/BuckanovNikita/cveta2/commit/56ac3f2a813044db57dc046ca30d033cea9df4c7))

- **cache**: State exactly what the folder guards cover after the final review
  ([`c1577fd`](https://github.com/BuckanovNikita/cveta2/commit/c1577fd7b7cbc87b5af4f313bd09a22b813fe199))

- **config**: Align the migration docs with the code
  ([`4b53309`](https://github.com/BuckanovNikita/cveta2/commit/4b533090b7de4948907e097c248bd717091c90b1))

- **config**: Document the one-step migration of the personal configuration
  ([`97bf00f`](https://github.com/BuckanovNikita/cveta2/commit/97bf00fcef78f9ca7a432aa3c185985371b26f5e))

- **config**: Quote the migration diagnostics completely
  ([`1e6f6b3`](https://github.com/BuckanovNikita/cveta2/commit/1e6f6b3bce0d72fa1be18c02321c0054d814bdb3))

- **config**: Scope the suppressed leftover-paths warning to commands other than doctor
  ([`c803c40`](https://github.com/BuckanovNikita/cveta2/commit/c803c406eed05eee30956b7b8142fb436900a224))

- **config**: Show the one-command team setup from CVAT
  ([`1db00c1`](https://github.com/BuckanovNikita/cveta2/commit/1db00c1b48fb575b27fc9b6658ad1564b91ce641))

- **convert**: Say which directories the unreadable directory warning names
  ([`10150a7`](https://github.com/BuckanovNikita/cveta2/commit/10150a70d6b0aec3c6c3e20f935b568c39a3d567))

- **dataset**: Name the shared cache folder in the unusable local root error
  ([`44830b8`](https://github.com/BuckanovNikita/cveta2/commit/44830b8e2ecdf5754abddac33be6ecb4c314d17a))

- **doctor**: Say the depth warning comes for every directory at the limit
  ([`b487029`](https://github.com/BuckanovNikita/cveta2/commit/b48702995eb4814bd59e8d07874ed88a3c496ba6))

- **fetch**: Do not close the list of reasons for an empty image_path
  ([`53b900a`](https://github.com/BuckanovNikita/cveta2/commit/53b900ae23a87d045786d66239703006e9248a25))

- **fetch**: Quote the shared cache folder warnings fetch can print
  ([`1ff9efa`](https://github.com/BuckanovNikita/cveta2/commit/1ff9efa5055e2285851c4908e54b366c53b7663b))

- **setup**: Say exactly when the cache folder roots are checked and created
  ([`0ce7505`](https://github.com/BuckanovNikita/cveta2/commit/0ce7505c70db043f26efc504890a5043a2ed2f72))

### Features

- **bundle**: Skip an unavailable local root that no row uses
  ([`6511d43`](https://github.com/BuckanovNikita/cveta2/commit/6511d43fd318f99389aa2edb6e7bbffe6addc6be))

- **cache**: Add the run-scoped shared cache folder set
  ([`4877e5c`](https://github.com/BuckanovNikita/cveta2/commit/4877e5cd8b58c846305bb74b1fc28492fe4ab6a7))

- **cache**: Invalidate annotation entries in every shared cache folder
  ([`e44e0e6`](https://github.com/BuckanovNikita/cveta2/commit/e44e0e6b1318f8e1453825b81a478666e45c5fa5))

- **cache**: Keep annotation entries in the shared cache folders
  ([`d8f08c1`](https://github.com/BuckanovNikita/cveta2/commit/d8f08c169d59753c33d698b9632edc05df86576e))

- **cache**: Read and write annotation entries in every shared cache folder
  ([`9346fd3`](https://github.com/BuckanovNikita/cveta2/commit/9346fd37ae68210b6695d04568944f0bfb439966))

- **cli**: Open a CVAT client at an explicit address
  ([`794d7e7`](https://github.com/BuckanovNikita/cveta2/commit/794d7e7da01b343d03d02a3a94df0df0ddab0ad1))

- **config**: Accept shared cache folders in the global configuration
  ([`25d8fe4`](https://github.com/BuckanovNikita/cveta2/commit/25d8fe40db22acc91497590c05f0029c3f1fa45a))

- **config**: Add missing project definitions to a global file under its lock
  ([`166207f`](https://github.com/BuckanovNikita/cveta2/commit/166207f9cf7d2a3e68c45ac2c4339b5218520aca))

- **config**: Build a current personal file from the migration keep-list
  ([`63fc8c2`](https://github.com/BuckanovNikita/cveta2/commit/63fc8c2df6a2d0f1376226046c7a8179c73b2e07))

- **config**: Create a global file with definitions and shared cache folders
  ([`13e6ebb`](https://github.com/BuckanovNikita/cveta2/commit/13e6ebb68d93021634184a1eb0c09373c0204586))

- **config**: Key new project definitions by one rule
  ([`6119443`](https://github.com/BuckanovNikita/cveta2/commit/6119443e8e208143b11a1b7cbfed66173fbfff72))

- **config**: Migrate an old personal configuration before every command
  ([`e895717`](https://github.com/BuckanovNikita/cveta2/commit/e8957175d6883c1325a1ecd008cdca66011dbc97))

- **config**: Migrate an old personal file in place with a private backup
  ([`8637a22`](https://github.com/BuckanovNikita/cveta2/commit/8637a22c32f446fc23731754b2abbbcaca33563b))

- **config**: Refuse older personal layouts in the Python API with MigrationRequired
  ([`9cf42f0`](https://github.com/BuckanovNikita/cveta2/commit/9cf42f042bf983bc91a3bf746a2a6d4b47c09282))

- **config**: Remove personal cache paths once the global file lists cache folders
  ([`ad38c32`](https://github.com/BuckanovNikita/cveta2/commit/ad38c325fbdce88b64c0df95b413422bb2dc2ecd))

- **config**: Resolve project image directories in the shared cache folders
  ([`caefc9f`](https://github.com/BuckanovNikita/cveta2/commit/caefc9f89b1d91eb873967fb3b42397175764a74))

- **config**: Resolve shared cache folders from the selected global file
  ([`fcb8bea`](https://github.com/BuckanovNikita/cveta2/commit/fcb8beab8ec02bde7eb93c62c3c26a52c658827c))

- **config**: Run setup --migrate-config without a preview or a new global file
  ([`08d6719`](https://github.com/BuckanovNikita/cveta2/commit/08d6719992cde07344f4a7ecffb097296ade4ffd))

- **config**: Use the global CVAT address when a personal file still holds one
  ([`bb35263`](https://github.com/BuckanovNikita/cveta2/commit/bb35263409c145770a47423d0c243c91db52e2de))

- **convert**: Find an image name in exactly one project directory of the shared cache folders
  ([`75a2640`](https://github.com/BuckanovNikita/cveta2/commit/75a2640304793d9b5acb76bc6afb4e571656aba2))

- **convert**: Search the shared cache folders for images
  ([`5069e19`](https://github.com/BuckanovNikita/cveta2/commit/5069e19c58c9e40e79a7185b5f5ef5515525ffac))

- **dataset**: List the shared cache folders as managed image roots
  ([`4b578ed`](https://github.com/BuckanovNikita/cveta2/commit/4b578edd4045f51844b129fb89ab1f13fd7e6a35))

- **doctor**: Check shared cache folders
  ([`2cd5c0b`](https://github.com/BuckanovNikita/cveta2/commit/2cd5c0ba09d35b2666dc9ed7d5ac9cf8391e7d88))

- **fetch**: Download images into the shared cache folders
  ([`aa439dc`](https://github.com/BuckanovNikita/cveta2/commit/aa439dc57cd879912539ea465787bbaa8f13d8ff))

- **fetch**: Record image paths and draft roots across several directories
  ([`2d46534`](https://github.com/BuckanovNikita/cveta2/commit/2d46534c8985c7188281d74b6b1c52360d064e7b))

- **images**: Expose folder transfers through the image port and client
  ([`7273552`](https://github.com/BuckanovNikita/cveta2/commit/7273552541791a3e5020a534a027a392fab36f45))

- **images**: Fill every shared cache folder when downloading images
  ([`a8866cb`](https://github.com/BuckanovNikita/cveta2/commit/a8866cb9af22e33034c22a146df3cf2277e82189))

- **images**: Fill every shared cache folder when syncing a prefix
  ([`4f46a51`](https://github.com/BuckanovNikita/cveta2/commit/4f46a519e3dfc42ae372b8ff4493cf01e75410c9))

- **s3-sync**: Sync one project into the shared cache folders
  ([`251bab4`](https://github.com/BuckanovNikita/cveta2/commit/251bab465e6a8587a49b69261889efea2b9fcd86))

- **setup**: Choose the CVAT address of a global file created from CVAT
  ([`892b906`](https://github.com/BuckanovNikita/cveta2/commit/892b906f70795e563a850b998e7ed5aae3cbf5e1))

- **setup**: Create the global configuration from CVAT with --from-cvat
  ([`ffcfbcd`](https://github.com/BuckanovNikita/cveta2/commit/ffcfbcd6e330b8eeb6065f139e378229e5d8c714))

- **setup**: Extend an existing global configuration from CVAT
  ([`9a4697d`](https://github.com/BuckanovNikita/cveta2/commit/9a4697dfc8081e397035c6840f96c421832f41f4))

- **setup**: Refuse options that do not combine with --from-cvat
  ([`342338c`](https://github.com/BuckanovNikita/cveta2/commit/342338c0b58fbba7818f7b83e3a6b5abf2ae15f4))

- **setup**: Refuse personal cache paths once the team lists cache folders
  ([`aa41b7e`](https://github.com/BuckanovNikita/cveta2/commit/aa41b7eab46370282ee4bb2d967b4e5ac9f8c65c))

- **setup**: Set shared cache folders with setup --global --cache-folder
  ([`efdbabb`](https://github.com/BuckanovNikita/cveta2/commit/efdbabb465dd3d9156f200e2ba735f644fdab04d))

- **setup**: Show shared cache folders in setup --list
  ([`c3b6e63`](https://github.com/BuckanovNikita/cveta2/commit/c3b6e632da999bdaabe0121b604b8018469b3eff))

- **upload**: Search the shared cache folders for images to upload
  ([`6dcd37b`](https://github.com/BuckanovNikita/cveta2/commit/6dcd37b03fe94df3558f6d7393c077ae5901baee))

### Refactoring

- **config**: Remove the two-file migration with its preview, journal and recovery
  ([`9545e06`](https://github.com/BuckanovNikita/cveta2/commit/9545e069ca01420b0ea026c239b582f61b4a05cd))

- **dataset**: Drop the unused root checks of managed publication
  ([`1bc163f`](https://github.com/BuckanovNikita/cveta2/commit/1bc163f0349b23797679b13061bf5e8de617d0c8))

### Testing

- Pin the remaining search and root-check rules found by the final review
  ([`a06645c`](https://github.com/BuckanovNikita/cveta2/commit/a06645cb0e16aa01216b90680296992e8c75d68f))

- **cache**: Pin invalidation when the annotation directory of a folder is a symlink
  ([`5c376af`](https://github.com/BuckanovNikita/cveta2/commit/5c376af01534cbb3f9b5528e113f83a9c8401577))

- **cache**: Pin the back-fill skip and the invalid-configuration warning
  ([`a48350d`](https://github.com/BuckanovNikita/cveta2/commit/a48350d950eb9418a011414864ee8e44275e5dc4))

- **cli**: Pin what the explicit-address client reads and applies
  ([`8ece309`](https://github.com/BuckanovNikita/cveta2/commit/8ece309e124600db57807be782dcfcee994cda40))

- **config**: Accept any mapping as global sections in the split-config helper
  ([`47e4adb`](https://github.com/BuckanovNikita/cveta2/commit/47e4adb3543109b9a270f326ed1872e7f268fd4f))

- **config**: Expect the destination rule without the ClearML names
  ([`6da864e`](https://github.com/BuckanovNikita/cveta2/commit/6da864eb7fb25ebf290069942806b696f178c31d))

- **config**: Pin what adding discovered projects leaves alone
  ([`e1e19cd`](https://github.com/BuckanovNikita/cveta2/commit/e1e19cd4850ba81a1f39dfdb6b0ec3579d1a2e91))

- **config**: Pin what the cache-path cleanup keeps and reports
  ([`03e3f33`](https://github.com/BuckanovNikita/cveta2/commit/03e3f33ecb7ce662716e73ec892c5ec29b9b5d06))

- **config**: Write current personal and global fixtures directly
  ([`6d2024a`](https://github.com/BuckanovNikita/cveta2/commit/6d2024a43e8527b2de2e223cfb429b58c6421219))

- **convert**: Cover the personal-file faults and the image_path order
  ([`f1db03e`](https://github.com/BuckanovNikita/cveta2/commit/f1db03e761e412338784dc8f3cebe7ba527bd23e))

- **doctor**: Pin that the descriptor repair still grants group access in a folder
  ([`d2a7305`](https://github.com/BuckanovNikita/cveta2/commit/d2a73057ba7450585485f677279752830096f0da))

- **fetch**: Pin the read-only run, the overrides and --no-images with shared cache folders
  ([`63bc652`](https://github.com/BuckanovNikita/cveta2/commit/63bc652976003119bf6ff59c497ddf91f33f0f51))

- **images**: Cover a symlinked level and a copy no target takes
  ([`00aa439`](https://github.com/BuckanovNikita/cveta2/commit/00aa439ca75a092859ee4970f0be717ba7756e91))

- **images**: Pin that an image a read-only folder holds is not failed before the request
  ([`f827e20`](https://github.com/BuckanovNikita/cveta2/commit/f827e20407f68f59eb0f25f92e961fe6c7a98011))

- **setup**: Pin the address warning, the unchanged folder list and the remaining rules of
  --from-cvat
  ([`b5014e2`](https://github.com/BuckanovNikita/cveta2/commit/b5014e2701754513841b3b44ea8286883068d13a))

- **setup**: Pin the cache folder refusals by their own errors
  ([`e5fb5c8`](https://github.com/BuckanovNikita/cveta2/commit/e5fb5c878790a5baf913b882e1914980562e18ab))

### Breaking Changes

- **fetch**: With cache_folders in the global configuration, fetch and fetch-task put images into
  <folder>/images/<organization>/<CVAT project name>.<CVAT ID>/ of every shared cache folder, never
  prompt for an image directory, and ignore the personal image_cache and cache.images_root paths.


## v0.20.0 (2026-11-29)

### Bug Fixes

- **deps**: Fetch the public dataset contract over HTTPS
  ([`71754ca`](https://github.com/BuckanovNikita/cveta2/commit/71754ca04d0fe31eaa2a69a0ffba58e789f17810))

- **docs**: Check formatted task choices and parent versions (SIP-463)
  ([`b9f7945`](https://github.com/BuckanovNikita/cveta2/commit/b9f7945173605f44133297e5c693cc67b278fee8))

- **docs**: Match quoted diagnostics to their command handlers (SIP-463)
  ([`5201364`](https://github.com/BuckanovNikita/cveta2/commit/520136493004213f1c57d4c5cf2c3e77ec50aac0))

- **integration**: Report the installed runner generation after refresh (SIP-469)
  ([`d28d0f2`](https://github.com/BuckanovNikita/cveta2/commit/d28d0f278e129a643bc943e99e832dd4c9138327))

### Continuous Integration

- **docs**: Run the repository documentation checks on every PR (SIP-462)
  ([`93e5638`](https://github.com/BuckanovNikita/cveta2/commit/93e563892a516b76b83a51c1f01320dd5425722f))

- **docs**: Validate complete diagnostic quotations on pull requests (SIP-463)
  ([`35568d7`](https://github.com/BuckanovNikita/cveta2/commit/35568d74ef5cf832affc74cd9f52f73d91a6d5cb))

- **review**: Apply the coding standards to PR reviews (SIP-461)
  ([`82824dd`](https://github.com/BuckanovNikita/cveta2/commit/82824ddb97127430944ee36448779b885eaa4e5c))

### Documentation

- **audit**: Reconcile the 30 historical fix reports (SIP-463)
  ([`fddb1d6`](https://github.com/BuckanovNikita/cveta2/commit/fddb1d6259ff6acd56ae825abbe69fe448a6632f))

- **ci**: Record red and green pull-request checks (SIP-463)
  ([`18b413a`](https://github.com/BuckanovNikita/cveta2/commit/18b413a2b9106b2ba27f458a7e6d7f4b492a460f))

- **commands**: Quote complete diagnostics and label external examples (SIP-463)
  ([`6a56e1f`](https://github.com/BuckanovNikita/cveta2/commit/6a56e1f156c3249401683a571abc5fec9c7e18ed))

- **integration**: Record seeded wheel and registry probe (SIP-466)
  ([`bd30707`](https://github.com/BuckanovNikita/cveta2/commit/bd307077cc920e148d3f36b0a73f11aba3f23efc))

- **review**: Define three enforceable coding standards (SIP-461)
  ([`d889443`](https://github.com/BuckanovNikita/cveta2/commit/d889443e1a80dc5ea036634f08719091241fd46e))

- **workflows**: Verify live publication across builds and fix small splits (SIP-470, SIP-471)
  ([`657f69b`](https://github.com/BuckanovNikita/cveta2/commit/657f69b6af03b46a699d48b1d3ea1cddb1f4ad52))

### Features

- **integration**: Run and refresh checkout wheels in kept sessions (SIP-467, SIP-469)
  ([`229da08`](https://github.com/BuckanovNikita/cveta2/commit/229da085725221eb9c12726528e4f4efe143c430))

- **integration**: Serve the seeded project class registry (SIP-468)
  ([`9613662`](https://github.com/BuckanovNikita/cveta2/commit/96136628eb9411ea115550a7e335d4fcd7e251c5))

### Testing

- **ci**: Exercise the missing documented flag control (SIP-462)
  ([`7b57b0c`](https://github.com/BuckanovNikita/cveta2/commit/7b57b0caf6f354f2def1ac8549f3960150b715f3))

- **ci**: Restore the documented flag after the negative control (SIP-462)
  ([`70ef813`](https://github.com/BuckanovNikita/cveta2/commit/70ef8138648f949cd7af36e411289214bb698ded))

- **cli**: Check hint flags and replay ignore remedies (SIP-464)
  ([`4901eab`](https://github.com/BuckanovNikita/cveta2/commit/4901eab262181e022070554f6a53ef67cd029822))

- **cvat**: Exercise real SDK session cookies in diagnostics (SIP-465)
  ([`c98baab`](https://github.com/BuckanovNikita/cveta2/commit/c98baabae0adf990e94b5e8d6b3c97ff08b6ac48))


## v0.19.0 (2026-11-29)

### Features

- **bundle**: Validate versioned detection datasets before publication
  ([`c5d972e`](https://github.com/BuckanovNikita/cveta2/commit/c5d972e4d67082b758922646eaaf6762b405e8c5))


## v0.18.0 (2026-11-28)

### Bug Fixes

- **cli**: Correct five messages that described something else (SIP-366)
  ([`c9c0736`](https://github.com/BuckanovNikita/cveta2/commit/c9c0736341b1ef729c7a5e73187f5818f832914b))

- **cli**: End an operating-system error with a message, not a traceback (SIP-366)
  ([`03cae2f`](https://github.com/BuckanovNikita/cveta2/commit/03cae2f478295b29eaad06d6b16111f2b4789e33))

- **cli**: Keep JSON parseable and unattended diagnostics safe
  ([`98854d5`](https://github.com/BuckanovNikita/cveta2/commit/98854d5ef6f0e0f78dad63658fa8d74f319990f3))

- **cli**: Refuse every prompt when standard input is not a terminal (SIP-370)
  ([`bdb9d98`](https://github.com/BuckanovNikita/cveta2/commit/bdb9d984be1b2cf6c413d2743a819ce004ce2e7e))

- **cli**: Refuse prompts on a closed stdin stream and share one predicate (SIP-370)
  ([`4ee6531`](https://github.com/BuckanovNikita/cveta2/commit/4ee65313f3f6e137d65aa2dd6a518c12d6ee4e31))

- **cli**: Refuse the project picker before any CVAT call (SIP-366)
  ([`c47d0f6`](https://github.com/BuckanovNikita/cveta2/commit/c47d0f68ce76776f9a9a57ec7afea5f0632ad9d7))

- **config**: Give the reason when a whole-file rule of the global file fails (SIP-366)
  ([`79eb402`](https://github.com/BuckanovNikita/cveta2/commit/79eb4026a4696d52fca4f0226c686efa771b4f05))

- **config**: Keep environment values out of the worker and retry warnings (SIP-342)
  ([`947c55e`](https://github.com/BuckanovNikita/cveta2/commit/947c55eabbf46ad7d1b906127e662015bbd0640a))

- **cvat**: Keep request IDs readable when CVAT sends a cookie flag (SIP-366)
  ([`c04dd0f`](https://github.com/BuckanovNikita/cveta2/commit/c04dd0f048cbe94a1bb674457e7d0ffddfce3671))

- **dataset**: Hide refused values and keep JSON on stdout across calls (SIP-371)
  ([`a408b9e`](https://github.com/BuckanovNikita/cveta2/commit/a408b9e8c81545ddb95bb272cfe80573b9eb0fee))

- **dataset**: Keep stdout for the JSON document until the process ends (SIP-371)
  ([`4ce1c0e`](https://github.com/BuckanovNikita/cveta2/commit/4ce1c0e2eb97a973db28421938e08e76290b0e29))

- **fetch**: Treat a missing terminal like CVETA2_NO_INTERACTIVE (SIP-370)
  ([`8859181`](https://github.com/BuckanovNikita/cveta2/commit/885918131f4ea42fb6c5f585bd06030dbcbef518))

- **ignore**: Name the real flags in hints and report a change only once saved (SIP-366)
  ([`ec1cf47`](https://github.com/BuckanovNikita/cveta2/commit/ec1cf476b1a6eb383b0647537df6cd168998cd31))

- **merge**: Leave reopened images out of the old-side counts (SIP-366)
  ([`92741cf`](https://github.com/BuckanovNikita/cveta2/commit/92741cf692aca7a7f91db6088243fe5b024957e2))

- **s3-sync**: Refuse --root when --project holds only spaces (SIP-366)
  ([`327d06c`](https://github.com/BuckanovNikita/cveta2/commit/327d06cf56dccefb4977b9b99917b36fc785f69e))

- **verify**: Complete three messages of verify and upload-dataset (SIP-366)
  ([`cc80e49`](https://github.com/BuckanovNikita/cveta2/commit/cc80e49cf4badd7c6b63b3f152757280d4ec6f5c))

### Continuous Integration

- **release**: Push release commits with a deploy key
  ([`813816e`](https://github.com/BuckanovNikita/cveta2/commit/813816e7fd67e8f233a4ccd60f50b3c9320eff49))

### Documentation

- Add the managed dataset full-flow page (SIP-366)
  ([`d100ade`](https://github.com/BuckanovNikita/cveta2/commit/d100ade30b43196ccbe80bae89db4c8eeb337058))

- Align the scenarios, the index and the README with the audited pages (SIP-366)
  ([`d9c6c48`](https://github.com/BuckanovNikita/cveta2/commit/d9c6c4886a4b06207348a906057cb863406dfcdc))

- Correct statements that differ from the code (SIP-366)
  ([`9cfd147`](https://github.com/BuckanovNikita/cveta2/commit/9cfd147fb250d89f674c389013b668d34e995d6d))

- Correct the configuration, dataset format and cache pages (SIP-366)
  ([`2df4a65`](https://github.com/BuckanovNikita/cveta2/commit/2df4a65a87e2151bff1163589850f03fbfcab298))

- Correct the scenarios, the index and the README (SIP-366)
  ([`46b9ed3`](https://github.com/BuckanovNikita/cveta2/commit/46b9ed32d9bfe4908f62d1118b7a0de4778ca4e9))

- Correct two sentences found in the final review (SIP-366)
  ([`44efd2b`](https://github.com/BuckanovNikita/cveta2/commit/44efd2bc8450e47f98e983aa39f46d4320e8f525))

- Correct two statements on the managed dataset flow page (SIP-366)
  ([`62ad5d9`](https://github.com/BuckanovNikita/cveta2/commit/62ad5d98598732e52ae418aa53a53952f9fa1f02))

- Drop a blocker row the base branch already has (SIP-366)
  ([`402d61b`](https://github.com/BuckanovNikita/cveta2/commit/402d61b4f59cfe9ddc1c5889da061691c332b981))

- Expand product and engineering architecture guidance
  ([`1d513e3`](https://github.com/BuckanovNikita/cveta2/commit/1d513e3a1bff5293b2828ca266f8f729d65bca10))

- Prove the configuration, dataset format and cache pages line by line (SIP-366)
  ([`5e6a2b6`](https://github.com/BuckanovNikita/cveta2/commit/5e6a2b60b45f270850cf87930276a08ccf8d108e))

- Prove the managed dataset flow page line by line (SIP-366)
  ([`c2ac116`](https://github.com/BuckanovNikita/cveta2/commit/c2ac116102d7bdd711aea8ee9ccc3b7040eea22a))

- Replace engineering index with ADR links
  ([`9a2ad34`](https://github.com/BuckanovNikita/cveta2/commit/9a2ad3448b9c9e99542063b78857ad6a43a37aa5))

- Say which cache entries upload deletes (SIP-366)
  ([`fe3356c`](https://github.com/BuckanovNikita/cveta2/commit/fe3356c84dd2ac6ea149b2dc5929022ab2cd00c8))

- **adr**: Correct sentences in ADRs 0006, 0008 and 0012 (SIP-366)
  ([`8a9f7a9`](https://github.com/BuckanovNikita/cveta2/commit/8a9f7a9b5c805fcf34f37e52842a7dc5f0d75b08))

- **adr**: Correct sentences the current code contradicts (SIP-366)
  ([`43cabe5`](https://github.com/BuckanovNikita/cveta2/commit/43cabe59497c5a6b9dfee8479e9dcc65edad059b))

- **api**: Clarify S3 failure handling for sync, fetch and upload
  ([`cb49585`](https://github.com/BuckanovNikita/cveta2/commit/cb49585ffceff24ce604783995ab4d21facdedc5))

- **api**: Correct the Python API page (SIP-366)
  ([`0b507c7`](https://github.com/BuckanovNikita/cveta2/commit/0b507c71fb85444ca9d03126db7cd0ecadd23446))

- **api**: Prove the Python API page line by line (SIP-366)
  ([`26f58e4`](https://github.com/BuckanovNikita/cveta2/commit/26f58e44424887a38bc4c1478b93bba6dfd6576a))

- **commands**: Add three errors the pages did not list (SIP-366)
  ([`019817e`](https://github.com/BuckanovNikita/cveta2/commit/019817e546a00999f853848aaab6aeaf8d1a63d2))

- **commands**: Correct the command pages against the code (SIP-366)
  ([`0cdb27f`](https://github.com/BuckanovNikita/cveta2/commit/0cdb27f19fd36ee2eebbb9e5d222fe97781c117d))

- **commands**: List the class API failure of dataset fetch and verify (SIP-366)
  ([`d8952b0`](https://github.com/BuckanovNikita/cveta2/commit/d8952b0c2793f39747b33e7742a89f6105ac9e15))

- **commands**: Prove the command pages and bring three to the template (SIP-366)
  ([`a2fc680`](https://github.com/BuckanovNikita/cveta2/commit/a2fc680c979ded3a4ddb46faf15cc45a291f8bce))

- **dataset**: Trace managed publication and verify public contracts
  ([`a0f3045`](https://github.com/BuckanovNikita/cveta2/commit/a0f3045f7b278159874283143ce2c07cd45e0596))

- **evidence**: Record the verification pass and its live session (SIP-366)
  ([`8a0121a`](https://github.com/BuckanovNikita/cveta2/commit/8a0121a86ad6640a7602d56d22c1686fbcccff84))

- **glossary**: Drop a source link and settle the split wording (SIP-366)
  ([`02afd45`](https://github.com/BuckanovNikita/cveta2/commit/02afd45b2efc1e41026df4cacb863fa1bdcd3263))

- **glossary**: Tighten definitions and add the terms the pages use (SIP-366)
  ([`0414315`](https://github.com/BuckanovNikita/cveta2/commit/041431508e19648c2525f5bb81d76fb4c7186554))

### Features

- **packaging**: Ship typed wheels and expose the installed CLI version
  ([`21f2f49`](https://github.com/BuckanovNikita/cveta2/commit/21f2f495d6d9c29ddb219105c9696f7359a23bf7))

### Refactoring

- **cli**: Let the command registry assign the failure exit status (SIP-371)
  ([`962dec7`](https://github.com/BuckanovNikita/cveta2/commit/962dec710ab85526f74d7b9368d0c02f909d9159))


## v0.17.0 (2026-11-28)

### Bug Fixes

- **convert**: Read each image header by default (SIP-174)
  ([`5765ed5`](https://github.com/BuckanovNikita/cveta2/commit/5765ed59455484723df08229bf3a2a3d3f1cad03))

- **s3**: Distinguish sibling frames in the same fetch (SIP-329)
  ([`60b7b60`](https://github.com/BuckanovNikita/cveta2/commit/60b7b6061530ed69c0c9b805781ac2a6ea90e53b))

- **s3**: Prevent sibling frame basename substitution (SIP-329)
  ([`8f93c50`](https://github.com/BuckanovNikita/cveta2/commit/8f93c50154a40ed291b1cdca736400ab70c0f52f))

### Features

- **config**: Bind project settings to CVAT IDs (SIP-330)
  ([`9ac6c00`](https://github.com/BuckanovNikita/cveta2/commit/9ac6c00147db8d5c865ec3e86853dc1d0fb51022))

### Refactoring

- Deduplicate validation and remove redundant checks
  ([`7d1e636`](https://github.com/BuckanovNikita/cveta2/commit/7d1e636f32d642216717b0c693881e03d510995c))


## v0.16.2 (2026-11-27)

### Bug Fixes

- Name the task in the no-data error and explain skipped tasks in freshness checks (SIP-333)
  ([`618e645`](https://github.com/BuckanovNikita/cveta2/commit/618e6452c330de150efdb988cf0a71c6d44941f4))

- Skip CVAT tasks with no uploaded data instead of failing the fetch (SIP-333)
  ([`515d129`](https://github.com/BuckanovNikita/cveta2/commit/515d129438378ce7d74de75ac781f4bddce609bb))

### Testing

- Prove the task cache is live when checking a no-data task is never cached (SIP-333)
  ([`f0bbeba`](https://github.com/BuckanovNikita/cveta2/commit/f0bbeba2f14c8539b762cc8e3fa3ae80425aff8a))


## v0.16.1 (2026-11-27)

### Bug Fixes

- **class-api**: Accept records without techClass, isPeriodical or isCritical (SIP-334)
  ([#39](https://github.com/BuckanovNikita/cveta2/pull/39),
  [`a1a6e87`](https://github.com/BuckanovNikita/cveta2/commit/a1a6e876dfa2d6bec1440f14a997f84ca65fe082))

### Documentation

- Record the bundle-workflow decisions and complete the 0.16.0 changelog (SIP-278)
  ([#38](https://github.com/BuckanovNikita/cveta2/pull/38),
  [`710b356`](https://github.com/BuckanovNikita/cveta2/commit/710b35648b156f81eb778880ccdbc340555ce2de))

- **adr**: Record four decisions of the bundle-workflow redesign
  ([#38](https://github.com/BuckanovNikita/cveta2/pull/38),
  [`710b356`](https://github.com/BuckanovNikita/cveta2/commit/710b35648b156f81eb778880ccdbc340555ce2de))

- **changelog**: List every breaking change of 0.16.0
  ([#38](https://github.com/BuckanovNikita/cveta2/pull/38),
  [`710b356`](https://github.com/BuckanovNikita/cveta2/commit/710b35648b156f81eb778880ccdbc340555ce2de))


## v0.16.0 (2026-11-25)

### Bug Fixes

- Accept an empty output bucket and keep one archive name constant
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Correct three user-facing texts of the bundle flow
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Drop the ignored class-answer fields from PrepareOptions
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Export the managed result types from the public package
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Hide URL credentials in verify option errors
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Keep split mistakes out of CVAT feedback and harden split tests
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Never print the line of a YAML syntax error
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Prefill a split only when the image's other cells agree with the parent
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Reconcile the configuration work with the Part 0 review fixes
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Refuse an unfilled split in upload-dataset with the same words as verify
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Refuse every credential-bearing api_url in dataset metadata
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Summarise the classes of a first preparation in one line
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Warn about a repeated upload before the parent check
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **config**: Close the final-review findings of the configuration and setup work
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **config**: Keep refusing unparsable URLs in the global file
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **config**: Let a user remove a local override of a project the global file no longer has
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **config**: Treat an empty overrides block as no override and tidy the merge error
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **config**: Write team values against the raw global file, never local overrides
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **doctor**: Never print ClearML credentials from request errors
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **doctor**: Report a non-HTTP answer from the ClearML server as unreachable
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **doctor**: Send the ClearML keys the way the SDK does
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **doctor**: Verify the ClearML configuration against the server
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **doctor**: Verify TLS with the same CA bundle as the ClearML SDK
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **managed**: Compare the CVAT server only for datasets with CVAT sources
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **managed**: Keep a pending receipt of a deleted task instead of stopping
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **managed**: Keep every class-coverage error in fetch a warning
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **managed**: Keep quarantines caused only by split mistakes out of CVAT feedback
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **managed**: Let --first start a lineage over an unreadable latest version
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **managed**: Name only split rows in split collisions
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **managed**: Name rejected rows at publish and check roots before hashing
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **managed**: Name the published and current split of each changed image
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **managed**: Never echo a source URI from a validation error
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **managed**: Read nothing from a non-managed latest version
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **managed**: Stop when the CVAT server differs from the one fetched
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **setup**: Check every remaining override before removing one value
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **setup**: Check the remaining overrides when a whole local block is removed
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **setup**: Hide URL credentials in setup --list
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

### Features

- Add class coverage, split carry-over and traceable-task rules for bundles
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Add the dataset draft model and preparation value resolution
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Build prepared-bundle sources as a deterministic tar.gz
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Bundle workflow — fetch, verify, upload and managed datasets without the hash lock (SIP-278)
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Configure once — global publication settings, local overrides and one setup command (SIP-279)
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Fetch, verify, edit, upload-dataset — the bundle flow (SIP-283)
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- List changed splits of published images under pending
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Make ClearML a required dependency ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Make ClearML required and remove the split policy (SIP-306)
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Managed dataset commands without the hash lock (SIP-280)
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Prepare bundles from the draft, flags and parent without class questions
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Publish the current bundle files without a hash lock
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Remove the split policy; dataset prepare propagates published splits
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Verify prepares a bundle from a directory with cleanup on by default
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Write a draft dataset.yaml and class coverage warnings on full fetch
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **config**: Add per-project publication settings and the local_overrides switch
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **config**: Read local overrides into the effective configuration
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **config**: Select the global configuration with --global-config and CVETA2_GLOBAL_CONFIG
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **config**: Write publication fields, the overrides switch, new definitions and local overrides
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **doctor**: Check the ClearML configuration
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **managed**: Add split-rule, registry and source comparison helpers
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **managed**: Dataset prepare cleans by default and reports pending items like verify
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **managed**: Only a newly completed CVAT task stops a managed command
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **managed**: Publish validates current files, keeps published splits and rebuilds bookkeeping
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **managed**: Stop refusing on configuration and registry fingerprints
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **managed**: Warn about class coverage in dataset fetch
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **managed**: Write format-3 preparations without checksums
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **setup**: List the effective configuration with value origins
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **setup**: Merge setup-cache into setup and add the global wizard
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **setup**: Set, unset and create configuration values with option flags
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

### Refactoring

- Drop the legacy split-policy handling ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Drop the old global-configuration spellings and the setup-cache rejection
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Pass the published file list, output_uri and parent files through the ClearML store
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Start managed lineages explicitly with --first instead of adopting non-managed parents
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- **doctor**: Send the ClearML login check through requests
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

### Testing

- Cover --first over a version without dataset.yaml and in an empty dataset
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Drop the tests that only assert the old spellings are gone
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

- Pin that upload-dataset never publishes a row without a valid split
  ([#37](https://github.com/BuckanovNikita/cveta2/pull/37),
  [`571a35a`](https://github.com/BuckanovNikita/cveta2/commit/571a35a9cfc53d43a378f7de33cfbd85da3c8e77))

### Breaking Changes

- The clearml extra is removed; ClearML is always installed. Install lines that still name
  cveta2[clearml] get an unknown-extra warning.

- datasets.<name>.splits is removed; dataset prepare no longer assigns splits to new images, it only
  carries published splits by image content.

- A shared configuration that still has datasets.<name>.splits is rejected as an unknown key, and a
  parent published by cveta2 0.15 with managed.definition.splits is no longer read as a managed
  parent.

- dataset prepare and dataset publish refuse a parent version without managed metadata instead of
  adopting it; start a managed lineage over such versions with dataset prepare --first
  (prepare_managed_dataset(first=True)), which publishes a first version with no parent.

- `cveta2 setup-cache` is removed; `cveta2 setup` asks its questions, `cveta2 setup --list` replaces
  `setup-cache --list`, and per-project ignored prefix and annotation cache in S3 move to
  `cveta2 setup --global`.

- The --project-config flag, the CVETA2_PROJECT_CONFIG environment variable and the personal key
  project_config are removed; use --global-config, CVETA2_GLOBAL_CONFIG and global_config.

- Prepared bundles hold sources.tar.gz and no preparation.json; upload-dataset publishes four files
  and refuses a changed split of a published image unless --force-resplit.

- PrepareOptions.clean defaults to True and project is optional; MissingDecisions no longer has
  class kinds; an empty split no longer blocks preparation, a class without a bbox does, and a
  missing image file stops it.

- PrepareOptions no longer accepts accept_default_classes or accept_class_changes.

- verify <directory> prepares a bundle without --bundle and accepts cleanup unless --no-clean.

- Edited, reopened or removed tasks, label changes and replaced S3 CSV objects now warn instead of
  refusing; their findings are not delivered.

- A changed source definition only warns; the class registry is compared by class names and
  numbers.

- preparation.json is format_version 3 without hashes and preparation.sha256 is gone; a preparation
  of another format must be prepared again.

- dataset prepare accepts cleanup by default (--no-clean opts out); a class without a bbox or one
  image in two splits blocks the preparation.

- dataset publish rewrites the derived assignments, task lists and definition copy in dataset.yaml
  and tasks.yaml, and refuses a published image whose split changed unless --force-resplit is given.


## v0.15.1 (2026-11-21)

### Bug Fixes

- Fail on missing images, share one bbox clip rule, reject non-canonical upload names (SIP-172,
  SIP-173, SIP-235) ([#31](https://github.com/BuckanovNikita/cveta2/pull/31),
  [`9492a39`](https://github.com/BuckanovNikita/cveta2/commit/9492a39fe1416fc9b924e4a2bf3938e0a188c749))

### Refactoring

- Declare type aliases with the type statement (SIP-215)
  ([`245f181`](https://github.com/BuckanovNikita/cveta2/commit/245f181089bf33a8c18012bf85bea1e1b5be5ad3))

- Enforce @override on overriding methods (SIP-214)
  ([#25](https://github.com/BuckanovNikita/cveta2/pull/25),
  [`6debf17`](https://github.com/BuckanovNikita/cveta2/commit/6debf1757f8f238a200211ab09aab4a5986ac661))

### Testing

- **integration**: Move the live-test stack to CVAT server 2.82.0 (SIP-231)
  ([#30](https://github.com/BuckanovNikita/cveta2/pull/30),
  [`c5e9df1`](https://github.com/BuckanovNikita/cveta2/commit/c5e9df1fede1e3e93ac713a57d58804e86e025df))


## v0.15.0 (2026-11-21)

### Build System

- Ship DOCS.md instead of GLOSSARY.md in the sdist
  ([#21](https://github.com/BuckanovNikita/cveta2/pull/21),
  [`118177c`](https://github.com/BuckanovNikita/cveta2/commit/118177cc96ed4a055a60083a755f94ce98db57b9))

- **release**: Keep the version in the package so a release leaves uv.lock alone (SIP-149)
  ([#20](https://github.com/BuckanovNikita/cveta2/pull/20),
  [`332dfb0`](https://github.com/BuckanovNikita/cveta2/commit/332dfb025388cb117a55f72618b900f60fc600b9))

### Documentation

- Add a short Russian README so the package builds again (SIP-161)
  ([#22](https://github.com/BuckanovNikita/cveta2/pull/22),
  [`027616d`](https://github.com/BuckanovNikita/cveta2/commit/027616d5dea7130f459fe97298c525d79760696e))

- Add configuration and cache pages with setup, setup-cache and doctor (SIP-164)
  ([#22](https://github.com/BuckanovNikita/cveta2/pull/22),
  [`027616d`](https://github.com/BuckanovNikita/cveta2/commit/027616d5dea7130f459fe97298c525d79760696e))

- Add details found in a serial live re-check (SIP-160)
  ([#22](https://github.com/BuckanovNikita/cveta2/pull/22),
  [`027616d`](https://github.com/BuckanovNikita/cveta2/commit/027616d5dea7130f459fe97298c525d79760696e))

- Add Russian user documentation for the CLI, Python API and dataset format (SIP-160)
  ([#22](https://github.com/BuckanovNikita/cveta2/pull/22),
  [`027616d`](https://github.com/BuckanovNikita/cveta2/commit/027616d5dea7130f459fe97298c525d79760696e))

- Add the dataset command page for managed datasets (SIP-169)
  ([#22](https://github.com/BuckanovNikita/cveta2/pull/22),
  [`027616d`](https://github.com/BuckanovNikita/cveta2/commit/027616d5dea7130f459fe97298c525d79760696e))

- Add the domain glossary with the Russian wording of each term (SIP-162)
  ([#22](https://github.com/BuckanovNikita/cveta2/pull/22),
  [`027616d`](https://github.com/BuckanovNikita/cveta2/commit/027616d5dea7130f459fe97298c525d79760696e))

- Add the fetch, fetch-task, whats-new and s3-sync command pages (SIP-166)
  ([#22](https://github.com/BuckanovNikita/cveta2/pull/22),
  [`027616d`](https://github.com/BuckanovNikita/cveta2/commit/027616d5dea7130f459fe97298c525d79760696e))

- Add the labels, ignore and task command pages (SIP-165)
  ([#22](https://github.com/BuckanovNikita/cveta2/pull/22),
  [`027616d`](https://github.com/BuckanovNikita/cveta2/commit/027616d5dea7130f459fe97298c525d79760696e))

- Add the Python API page (SIP-170) ([#22](https://github.com/BuckanovNikita/cveta2/pull/22),
  [`027616d`](https://github.com/BuckanovNikita/cveta2/commit/027616d5dea7130f459fe97298c525d79760696e))

- Add the upload, merge and convert command pages (SIP-167)
  ([#22](https://github.com/BuckanovNikita/cveta2/pull/22),
  [`027616d`](https://github.com/BuckanovNikita/cveta2/commit/027616d5dea7130f459fe97298c525d79760696e))

- Add the verify and upload-dataset command pages (SIP-168)
  ([#22](https://github.com/BuckanovNikita/cveta2/pull/22),
  [`027616d`](https://github.com/BuckanovNikita/cveta2/commit/027616d5dea7130f459fe97298c525d79760696e))

- Add the workflows page and docs index, finish the README and glossary (SIP-171)
  ([#22](https://github.com/BuckanovNikita/cveta2/pull/22),
  [`027616d`](https://github.com/BuckanovNikita/cveta2/commit/027616d5dea7130f459fe97298c525d79760696e))

- Compress agent instructions and docs into AGENTS.md and DOCS.md
  ([#21](https://github.com/BuckanovNikita/cveta2/pull/21),
  [`118177c`](https://github.com/BuckanovNikita/cveta2/commit/118177cc96ed4a055a60083a755f94ce98db57b9))

- Compress agent instructions and docs into AGENTS.md and DOCS.md (SIP-159)
  ([#21](https://github.com/BuckanovNikita/cveta2/pull/21),
  [`118177c`](https://github.com/BuckanovNikita/cveta2/commit/118177cc96ed4a055a60083a755f94ce98db57b9))

- Correct three statements found in review (SIP-160)
  ([#22](https://github.com/BuckanovNikita/cveta2/pull/22),
  [`027616d`](https://github.com/BuckanovNikita/cveta2/commit/027616d5dea7130f459fe97298c525d79760696e))

- Describe the CSV columns, full-fetch files and prepared dataset directory (SIP-163)
  ([#22](https://github.com/BuckanovNikita/cveta2/pull/22),
  [`027616d`](https://github.com/BuckanovNikita/cveta2/commit/027616d5dea7130f459fe97298c525d79760696e))

- Drop facts the repository already states from AGENTS.md and DOCS.md
  ([`a1f7ddf`](https://github.com/BuckanovNikita/cveta2/commit/a1f7ddfe2f21edacdbf2ea67cd7c72347995bed8))

- Drop the manual restrictions section from the upload page (SIP-160)
  ([#22](https://github.com/BuckanovNikita/cveta2/pull/22),
  [`027616d`](https://github.com/BuckanovNikita/cveta2/commit/027616d5dea7130f459fe97298c525d79760696e))

- **agents**: Add agent skills setup with Linear as the issue tracker
  ([`dfdc890`](https://github.com/BuckanovNikita/cveta2/commit/dfdc890051ec28f2b3193d8ed961c7b12b2b4683))

### Features

- **cvat**: Require CVAT 2.82.0 (SIP-216)
  ([`24753f6`](https://github.com/BuckanovNikita/cveta2/commit/24753f69b2a789d03aca3cdb2364312d5efea6f6))

### Refactoring

- Lint as Python 3.12 and adopt PEP 695 generics and Self (SIP-213)
  ([#24](https://github.com/BuckanovNikita/cveta2/pull/24),
  [`79df55b`](https://github.com/BuckanovNikita/cveta2/commit/79df55b44bb62fe24990a148699afbe7ad535f4d))

### Breaking Changes

- **cvat**: The minimum supported CVAT server is 2.82.0, and upload.image_quality: 0 is rejected
  when the configuration is loaded (the allowed range is 1-100).


## v0.14.1 (2026-11-18)

### Build System

- **sdist**: Stop shipping the frozen contract files (SIP-144)
  ([#17](https://github.com/BuckanovNikita/cveta2/pull/17),
  [`4df7fd0`](https://github.com/BuckanovNikita/cveta2/commit/4df7fd00074a4214508170672f5bc0af11721217))

### Continuous Integration

- **release**: Pin checkout and setup-python to Node.js 24 releases (SIP-145)
  ([#16](https://github.com/BuckanovNikita/cveta2/pull/16),
  [`bf0ba54`](https://github.com/BuckanovNikita/cveta2/commit/bf0ba545109d0eb46289f377d3439a49efc34df3))

### Performance Improvements

- **managed**: Keep fetch reuse for sources whose definition did not change (SIP-147)
  ([#18](https://github.com/BuckanovNikita/cveta2/pull/18),
  [`9a06842`](https://github.com/BuckanovNikita/cveta2/commit/9a0684285414903406df19004efd984703b77fa6))


## v0.14.0 (2026-11-18)

### Bug Fixes

- **bundle**: Check reused yaml anchors once ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **bundle**: Keep pending deletions as evidence of an open task
  ([#15](https://github.com/BuckanovNikita/cveta2/pull/15),
  [`25d0dbe`](https://github.com/BuckanovNikita/cveta2/commit/25d0dbec224978179d9b263d821a99319b9cbe65))

- **bundle**: Report deeply nested yaml and json as upload errors
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **bundle**: Stop listing image extensions that cannot be decoded
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **cache**: Cache annotations per job and rebuild records every fetch
  ([#15](https://github.com/BuckanovNikita/cveta2/pull/15),
  [`25d0dbe`](https://github.com/BuckanovNikita/cveta2/commit/25d0dbec224978179d9b263d821a99319b9cbe65))

- **cache**: Cover invalidation when the cache settings cannot load
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **cache**: Invalidate the cache that the selected configuration names
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **cache**: Keep an unusable s3 mirror from breaking fetch and mutations
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **cache**: Keep the mirror on denied deletes and skip undated jobs
  ([#15](https://github.com/BuckanovNikita/cveta2/pull/15),
  [`25d0dbe`](https://github.com/BuckanovNikita/cveta2/commit/25d0dbec224978179d9b263d821a99319b9cbe65))

- **cache**: Serve a fully cached task with one CVAT request
  ([#15](https://github.com/BuckanovNikita/cveta2/pull/15),
  [`25d0dbe`](https://github.com/BuckanovNikita/cveta2/commit/25d0dbec224978179d9b263d821a99319b9cbe65))

- **client**: Treat non-decimal digits in selectors as names
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **client**: Warn about image names mark-deleted cannot match
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **config**: Create the migrated shared team file with the umask mode
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **config**: Keep concurrent shared-policy edits instead of reverting them
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **config**: Keep legacy migration working with the stricter s3 roots
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **config**: Name the file and position in shared YAML diagnostics
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **config**: Reject malformed s3 roots when configuration loads
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **config**: Report a damaged migration journal with its recovery steps
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **config**: Report an unreadable config directory as a typed error
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **config**: Report unreadable or unwritable personal config as a typed error
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **config**: Save the personal config atomically and owner-only
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **convert**: Clip out-of-image boxes in YOLO export
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **convert**: Clip out-of-image boxes in YOLO export (SIP-78)
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **convert**: Confine local image lookup to the search directory
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **convert**: Match prediction images by suffix case-insensitively
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **convert**: Name rounding in the dropped-box warning
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **convert**: Never use the previous export as its own image source
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **convert**: Probe fixed suffix cases instead of listing the directory
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **convert**: Reject linked yolo label and metadata destinations
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **convert**: Skip unreadable yolo labels and name bad inputs
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **cvat**: Report sdk connection setup failures as CvatApiError
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **cvat**: Return issue comments in creation order
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **cvat**: Stop urllib3 from replaying non-safe requests
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **cvat**: Translate sdk deserialization errors into CvatApiError
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **dataset**: Exit 2 on managed dataset operational errors
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **dataset**: Report an uncreatable managed fetch output parent
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **doctor**: Leave the per-user prompt history out of cache permission checks
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **fetch**: Completed tasks decide deletions; annotation cache per job (SIP-85, SIP-82)
  ([#15](https://github.com/BuckanovNikita/cveta2/pull/15),
  [`25d0dbe`](https://github.com/BuckanovNikita/cveta2/commit/25d0dbec224978179d9b263d821a99319b9cbe65))

- **hooks**: Keep commit-message validation active when hooks are skipped
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **integration**: Admit the session quota only on schedulable nodes
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **integration**: Bound live-session seeding with a deadline
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **integration**: Clean blocked setup after infrastructure loss
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **integration**: Delete a namespace whose create was accepted but not confirmed
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **integration**: Refuse to overwrite a kept session record from pytest
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **integration**: Report lost connectivity after readyz as unavailable
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **integration**: Stop seed children and request deletion first on interrupt
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **integration**: Tear sessions down on SIGTERM and stop by name past a bad record
  ([`d74addc`](https://github.com/BuckanovNikita/cveta2/commit/d74addc82076b67c6459c3a34bbf227f4380ead1))

- **integration**: Treat a refused API connection as an unavailable cluster
  ([`4bd3e32`](https://github.com/BuckanovNikita/cveta2/commit/4bd3e32d4c15352069798150ba6351a4c646e098))

- **labels**: Require retyped names when the usage count is incomplete
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **managed**: Bind fetch reuse and preparation to relevant fields only
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **managed**: Bind fetch reuse and preparation to relevant fields only (SIP-88)
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **managed**: Check s3 roots and source nesting at preparation
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **managed**: Keep a legacy parent's published splits on adoption
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **managed**: Preserve full label and registry evidence
  ([#3](https://github.com/BuckanovNikita/cveta2/pull/3),
  [`edeee69`](https://github.com/BuckanovNikita/cveta2/commit/edeee69bd20e5655653c4263fb864aef00dd7d54))

- **managed**: Preserve full label and registry evidence (SIP-99)
  ([#3](https://github.com/BuckanovNikita/cveta2/pull/3),
  [`edeee69`](https://github.com/BuckanovNikita/cveta2/commit/edeee69bd20e5655653c4263fb864aef00dd7d54))

- **managed**: Rebase pending feedback only to the end of its chain
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **managed**: Reject parents without dataset.yaml
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **managed**: Retry feedback after a sibling issue moved the task
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **managed**: Share the feedback ledger across preparations of one fetch
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **mutation**: Fail a run whose budget expires before any mutant is judged
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **mutation**: Retain expiry after graceful worker exit
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **partition**: Let only completed tasks decide deletions
  ([#15](https://github.com/BuckanovNikita/cveta2/pull/15),
  [`25d0dbe`](https://github.com/BuckanovNikita/cveta2/commit/25d0dbec224978179d9b263d821a99319b9cbe65))

- **partition**: Mark every reopened image in in_progress.csv
  ([#15](https://github.com/BuckanovNikita/cveta2/pull/15),
  [`25d0dbe`](https://github.com/BuckanovNikita/cveta2/commit/25d0dbec224978179d9b263d821a99319b9cbe65))

- **review**: Close cumulative remediation gaps
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **review**: Integrate review remediation (SIP-68)
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **review**: Resolve independent integration findings
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **s3**: End CLI S3 failures with a message naming the storage
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **s3**: Keep the per-transfer traceback below the CLI's default level
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **s3**: Log one line per failed transfer, keeping the traceback at debug
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **s3**: Translate only operational S3 failures
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **s3,upload**: CLI S3 failures without traceback; annotation-write checkpoint on resume (SIP-80,
  SIP-81) ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **s3-sync**: Fail the command when objects could not be downloaded
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **setup**: Attach an existing shared file from the setup wizard
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **setup**: Keep one-run environment overrides out of the attached-mode save
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **setup**: Treat closed standard input at a prompt as non-interactive
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **upload**: Drop the pending annotation mark when the task is replaced
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **upload**: Hold an exclusive lock for the whole upload run
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **upload**: Join prefix-relative server files onto the storage prefix
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **upload**: Let a definitively rejected task create run again
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **upload**: Name the storage when images fail to reach S3
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **upload**: Refuse unsafe image names before any lookup or remote effect
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **upload**: Report an unreadable --in-progress file as a typed error
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **upload**: Run unlocked without touching a lock file where fcntl is missing
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **upload**: Wait and re-check before resending interrupted annotations
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **verification**: Invalidate testmon history when pytest startup code changes
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **verify**: Accept the multi-issue issue_state that fetch writes
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **whats-new**: Ignore unusable task_id cells in the baseline
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **whats-new**: Skip a baseline sibling with invalid encoding
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

### Build System

- **deps**: Pillow 13 and drop undecodable image extensions (SIP-84)
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **deps**: Upgrade Pillow to 13.0.0 and require 11.3 or newer
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

### Continuous Integration

- **release**: Check the release subject and set the bot as author
  ([#14](https://github.com/BuckanovNikita/cveta2/pull/14),
  [`db3aca9`](https://github.com/BuckanovNikita/cveta2/commit/db3aca9de7fefc2247c3c9436b25f1a232afaf29))

- **release**: Cut releases with semantic-release after merges into main
  ([#14](https://github.com/BuckanovNikita/cveta2/pull/14),
  [`db3aca9`](https://github.com/BuckanovNikita/cveta2/commit/db3aca9de7fefc2247c3c9436b25f1a232afaf29))

- **release**: Cut releases with semantic-release after merges into main (SIP-143)
  ([#14](https://github.com/BuckanovNikita/cveta2/pull/14),
  [`db3aca9`](https://github.com/BuckanovNikita/cveta2/commit/db3aca9de7fefc2247c3c9436b25f1a232afaf29))

- **release**: Run plain semantic-release without the wrapper script
  ([#14](https://github.com/BuckanovNikita/cveta2/pull/14),
  [`db3aca9`](https://github.com/BuckanovNikita/cveta2/commit/db3aca9de7fefc2247c3c9436b25f1a232afaf29))

### Documentation

- Apply independent review of the contract wording changes
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- Describe the 60/20/20 managed split as a default
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- Keep snapshot guidance focused on user actions
  ([#3](https://github.com/BuckanovNikita/cveta2/pull/3),
  [`edeee69`](https://github.com/BuckanovNikita/cveta2/commit/edeee69bd20e5655653c4263fb864aef00dd7d54))

- State that the Linear contracts are active
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- State the Linear contracts are active and correct three guide statements (SIP-134, SIP-135,
  SIP-136, SIP-139) ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **agents**: Define the documentation-only gate and waiver by merge
  ([#6](https://github.com/BuckanovNikita/cveta2/pull/6),
  [`ef038f1`](https://github.com/BuckanovNikita/cveta2/commit/ef038f11933efa224559f8ddeb98a28f70963f84))

- **cache**: Describe invalidation and unavailable s3 mirror behaviour
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **cli**: Describe wizard attachment and the prompt-history exclusion
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **cli**: Keep the upload recovery notes as separate paragraphs
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **cli**: State that either a zero width or height stops the export
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **constitution**: Own one session namespace per live run
  ([`dac09b3`](https://github.com/BuckanovNikita/cveta2/commit/dac09b38bdd29a14e5845739699a40811fe5ee0c))

- **convert**: Describe export source exclusion and unreadable yolo inputs
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **managed**: Describe legacy parent adoption and csv-only parents
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **managed**: Scope when prepare or publish still need a new run
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **managed**: State when a policy edit needs a new fetch or lineage
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **plans**: Record the 2026-11-17 code review and its remediation plan
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **readme**: Align the rewritten guide with current behavior (SIP-89)
  ([#5](https://github.com/BuckanovNikita/cveta2/pull/5),
  [`66adb0a`](https://github.com/BuckanovNikita/cveta2/commit/66adb0a642c8b3bae5f8ccdab66a2088507e307e))

- **readme**: Bring the rewritten Russian guide up to date (SIP-89)
  ([#5](https://github.com/BuckanovNikita/cveta2/pull/5),
  [`66adb0a`](https://github.com/BuckanovNikita/cveta2/commit/66adb0a642c8b3bae5f8ccdab66a2088507e307e))

- **readme**: Correct the clearml extra scope and add install from main
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **readme**: Rewrite the user guide in plain language
  ([#5](https://github.com/BuckanovNikita/cveta2/pull/5),
  [`66adb0a`](https://github.com/BuckanovNikita/cveta2/commit/66adb0a642c8b3bae5f8ccdab66a2088507e307e))

- **release**: Stop merging while a release commit lacks its tag
  ([#14](https://github.com/BuckanovNikita/cveta2/pull/14),
  [`db3aca9`](https://github.com/BuckanovNikita/cveta2/commit/db3aca9de7fefc2247c3c9436b25f1a232afaf29))

- **specs**: Align lifecycle contract with the implemented commands
  ([`3fdde91`](https://github.com/BuckanovNikita/cveta2/commit/3fdde91da96f9d39467e503c7ba39355267fa746))

- **specs**: Correct measurement claims and kept-session design
  ([`a8e9324`](https://github.com/BuckanovNikita/cveta2/commit/a8e9324aaaef7dec188e3b038835151825f0fb13))

- **specs**: Record clean-tip acceptance of session-owned infrastructure
  ([`911621d`](https://github.com/BuckanovNikita/cveta2/commit/911621d1b6d2c7fd3ecd2f663b87b415be46efe0))

- **specs**: Record live verification of session-owned infrastructure
  ([`739c964`](https://github.com/BuckanovNikita/cveta2/commit/739c964f9f0bd594fc9ab76672a1739f123ee778))

- **specs**: Record test-phase interrupts and correct run attributions
  ([`63cd255`](https://github.com/BuckanovNikita/cveta2/commit/63cd25522f29c566a25840a944f6486e7d3451ed))

- **specs**: Specify session-owned live-test infrastructure
  ([`283fc7e`](https://github.com/BuckanovNikita/cveta2/commit/283fc7e9f6dfe97dd740ed90eb82e52351ea829d))

### Features

- **cvat**: Read job update times and per-job annotations
  ([#15](https://github.com/BuckanovNikita/cveta2/pull/15),
  [`25d0dbe`](https://github.com/BuckanovNikita/cveta2/commit/25d0dbec224978179d9b263d821a99319b9cbe65))

- **merge**: Drop old images reopened after a completed deletion
  ([#15](https://github.com/BuckanovNikita/cveta2/pull/15),
  [`25d0dbe`](https://github.com/BuckanovNikita/cveta2/commit/25d0dbec224978179d9b263d821a99319b9cbe65))

### Refactoring

- **convert**: Split per-directory image lookup out of resolve_images
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **managed**: Alias external registry field names
  ([#3](https://github.com/BuckanovNikita/cveta2/pull/3),
  [`edeee69`](https://github.com/BuckanovNikita/cveta2/commit/edeee69bd20e5655653c4263fb864aef00dd7d54))

- **upload**: Extract task creation from _ensure_task
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

### Testing

- Cover mutation gaps in config and class API
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- Pin reopen and layout edges found by mutation testing
  ([#15](https://github.com/BuckanovNikita/cveta2/pull/15),
  [`25d0dbe`](https://github.com/BuckanovNikita/cveta2/commit/25d0dbec224978179d9b263d821a99319b9cbe65))

- **architecture**: Flag clock, asyncio and path-walk effects in inner layers
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **bundle**: Give the legacy in-progress evidence a shape column
  ([#15](https://github.com/BuckanovNikita/cveta2/pull/15),
  [`25d0dbe`](https://github.com/BuckanovNikita/cveta2/commit/25d0dbec224978179d9b263d821a99319b9cbe65))

- **cli**: Check S3 exit messages and logs carry no traceback text
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **cli**: Stop reading stderr to prove an S3 exit has no traceback
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **convert**: Count several clipped and dropped boxes in one image
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **convert**: Cover output exclusion in both image lookup passes
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **doctor**: Decode the prompt history file name before building a path
  ([#4](https://github.com/BuckanovNikita/cveta2/pull/4),
  [`dda2fb2`](https://github.com/BuckanovNikita/cveta2/commit/dda2fb2dde7afd093175c6df62cd0f1bcc9b3623))

- **integration**: Check a moved job reaches the next cached fetch
  ([#15](https://github.com/BuckanovNikita/cveta2/pull/15),
  [`25d0dbe`](https://github.com/BuckanovNikita/cveta2/commit/25d0dbec224978179d9b263d821a99319b9cbe65))

- **integration**: Deploy session-owned CVAT, MinIO and ClearML
  ([`c8d26d8`](https://github.com/BuckanovNikita/cveta2/commit/c8d26d897708556c3be47f32a7457e7c407badc4))

- **integration**: Report blocked setup once and keep its cause
  ([`bbed6e0`](https://github.com/BuckanovNikita/cveta2/commit/bbed6e035ae3d9ebef116ec88f607a32dde275f6))

- **managed**: Pin fingerprint order, metadata binding and dataset lookup
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **managed**: Protect persisted evidence compatibility
  ([#3](https://github.com/BuckanovNikita/cveta2/pull/3),
  [`edeee69`](https://github.com/BuckanovNikita/cveta2/commit/edeee69bd20e5655653c4263fb864aef00dd7d54))

- **partition**: Pin the accepted edges of completed deletions
  ([#15](https://github.com/BuckanovNikita/cveta2/pull/15),
  [`25d0dbe`](https://github.com/BuckanovNikita/cveta2/commit/25d0dbec224978179d9b263d821a99319b9cbe65))

- **s3**: Pin the storage note on a failure inside an upload batch
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **s3-sync**: Cover --root and a skipped project in the command
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))

- **upload**: Resume after the pending mark could not be cleared
  ([#13](https://github.com/BuckanovNikita/cveta2/pull/13),
  [`14e3058`](https://github.com/BuckanovNikita/cveta2/commit/14e3058d5a3c20b07800f71570eb424e1cb0acb7))


## v0.13.3 (2026-11-09)

### Bug Fixes

- Serialize affected test selection
  ([`0405ea0`](https://github.com/BuckanovNikita/cveta2/commit/0405ea033510eaa90a624b8a8907de11b10206fd))

- Verify committed fixture changes in final hook runs
  ([`4f99a3e`](https://github.com/BuckanovNikita/cveta2/commit/4f99a3e7248e978f8a84ca7b886c8b65a0e2da15))

- **hooks**: Reject deleted workflow files before legacy fallback
  ([`e8c308c`](https://github.com/BuckanovNikita/cveta2/commit/e8c308ca81d2c0ee2288bb765ac7589546c77c47))

- **hooks**: Verify interpreter selection changes
  ([`e937b6f`](https://github.com/BuckanovNikita/cveta2/commit/e937b6fad31e619a0550df5a03822a8cf8dca3c7))

- **verification**: Preserve release gates and infrastructure outcomes
  ([`f2e8cc2`](https://github.com/BuckanovNikita/cveta2/commit/f2e8cc2eda7ca91a438e2d1748d8c7a8455c1399))

- **verification**: Retain Python 3.12 registry error handling
  ([`bd6ca39`](https://github.com/BuckanovNikita/cveta2/commit/bd6ca396ac837adc5865125d8762ac43eabc1b4b))

### Documentation

- Clarify domain boundaries and preserve specification meaning
  ([`936fa93`](https://github.com/BuckanovNikita/cveta2/commit/936fa932a95c69a0e5159a3685358c3600922c2a))

- Consolidate specifications into functional descriptions
  ([`c55c77e`](https://github.com/BuckanovNikita/cveta2/commit/c55c77ea088e242808bb6b344ed17ce57c10c101))

- Define self-contained functional behavior
  ([`8437049`](https://github.com/BuckanovNikita/cveta2/commit/843704982e012a6f4f24dcbf928b1023bf398826))

- Drop the portable usage skill stage
  ([`da52705`](https://github.com/BuckanovNikita/cveta2/commit/da5270599c07ea9108e0689ab6d28b6e91264873))

- Replace progress records with fresh product specifications
  ([`8b6b11f`](https://github.com/BuckanovNikita/cveta2/commit/8b6b11f52509e29136dc58cb185a6d711fd99541))

- Retarget dataset-contract links and name the pre-reset checkpoint
  ([`0bb9a24`](https://github.com/BuckanovNikita/cveta2/commit/0bb9a24d4a6c2e6caeadcb351f1454b394ace47f))

- **hooks**: Name the configured rewriting hook
  ([`3044f2b`](https://github.com/BuckanovNikita/cveta2/commit/3044f2bfe538d4f443c4a7f6821753e47e4ae070))

- **skills**: Fix live-test helper resolution and release push gate
  ([`30d0033`](https://github.com/BuckanovNikita/cveta2/commit/30d0033aff351000118d5f386ef71f4c7fc5645f))

- **verification**: Record acceptance and convergence evidence
  ([`31fcc31`](https://github.com/BuckanovNikita/cveta2/commit/31fcc3176d320e82fdec8954a349fece4eae71ff))

### Testing

- Remove development tooling self-tests
  ([`7422092`](https://github.com/BuckanovNikita/cveta2/commit/7422092ed1cc0bb05c843d17afcd20b319a8ad96))


## v0.13.2 (2026-11-06)

### Bug Fixes

- **scripts**: Address independent review of the scripts simplification
  ([`45d16e7`](https://github.com/BuckanovNikita/cveta2/commit/45d16e77004b0925f0394075374a4f433e6e792c))

### Build System

- **deps**: Drop the unused inline-snapshot dev dependency
  ([`fe42408`](https://github.com/BuckanovNikita/cveta2/commit/fe424085069da78df2820d95c2e00045df0adc25))

### Documentation

- Bind stand delivery evidence to the preserved candidate
  ([`c1137ec`](https://github.com/BuckanovNikita/cveta2/commit/c1137ecbf741b946afd2d06272dae95ef43e6de4))

- Close verified HTTPS stand delivery
  ([`fdfd09c`](https://github.com/BuckanovNikita/cveta2/commit/fdfd09c97772ae18affbf66df05391500eb94d0c))

- Reconcile HTTPS stand delivery and instruction receipts
  ([`6252649`](https://github.com/BuckanovNikita/cveta2/commit/62526490184e69d853ea45d8c58e3a1dab3795ab))

- Record managed dataset release acceptance
  ([`3ec0fc7`](https://github.com/BuckanovNikita/cveta2/commit/3ec0fc798058ab4875acba1c22d00ccd2f0ee414))

- **agents**: Refactor agent instructions and skills to current best practices
  ([`922a087`](https://github.com/BuckanovNikita/cveta2/commit/922a0873b5d7bdc0dafdb1b54d9ae40b691c9ace))

- **plans**: Cover the Spec Kit upgrade in the skills layout record
  ([`a4f89cb`](https://github.com/BuckanovNikita/cveta2/commit/a4f89cbbcf335a3b848f0949bb0149140e904b05))

- **plans**: Plan development speed changes and record open discussion
  ([`4cf5fdd`](https://github.com/BuckanovNikita/cveta2/commit/4cf5fdd7b7b2d5134fd9f3183c99b1a1b037ee3c))

- **plans**: Record the commit gate and acceptance of the gates simplification
  ([`ef9cf6e`](https://github.com/BuckanovNikita/cveta2/commit/ef9cf6e8c91b844a083291c94dea587d11f75054))

### Refactoring

- **gates**: Run every gate at commit and make mutation change-scoped
  ([`96e33be`](https://github.com/BuckanovNikita/cveta2/commit/96e33be3d482b86dacf450dcd753cb4ddb217650))

- **integration**: Replace the shell lifecycle with tests/integration/lifecycle.py
  ([`f2755c8`](https://github.com/BuckanovNikita/cveta2/commit/f2755c8f79d150abf315668e0cb8fbbbf158d7ca))

- **scripts**: Merge the mutation gate and drop CONTRIBUTING.md
  ([`28eeedd`](https://github.com/BuckanovNikita/cveta2/commit/28eeedd7e7d0646b45c2a3bc63db30c399c35bf3))

- **scripts**: Replace custom hooks and drop unused operator tools
  ([`89b607d`](https://github.com/BuckanovNikita/cveta2/commit/89b607d79514b7821b1461e0e7db656ccdc21331))

- **skills**: Keep policy in guidance and share skill sources via symlinks
  ([`f884ba5`](https://github.com/BuckanovNikita/cveta2/commit/f884ba53f26970ff048e40fbc965df07f040ffcd))

### Testing

- Restore review-flagged checks and add a Hypothesis explore profile
  ([`63c0fc4`](https://github.com/BuckanovNikita/cveta2/commit/63c0fc45f4c4875b1ffaa6c7bc394cdbb959ddf2))

- **convert**: Replace example lists with properties for conversion, partition and retry
  ([`b513825`](https://github.com/BuckanovNikita/cveta2/commit/b513825e30a34396e55f4ead99cafdf38eab063f))

- **core**: Fold origin-named test files into module tests and add merge properties
  ([`116e316`](https://github.com/BuckanovNikita/cveta2/commit/116e3165198e81e13b1d608387697e34afe7c523))

- **fetch**: Merge duplicated fetch scenarios and share the storage fake
  ([`b68919c`](https://github.com/BuckanovNikita/cveta2/commit/b68919c01b29f6675d4e235ae8394ce8e24b2335))

- **integration**: Record live HTTPS stand run and independent review
  ([`d3ef946`](https://github.com/BuckanovNikita/cveta2/commit/d3ef946bb4dc97d98690adff2684853a9437a5ff))

- **integration**: Use https docker.internal stands and report TLS failures
  ([`9174b14`](https://github.com/BuckanovNikita/cveta2/commit/9174b1432ac51b185e8e8a1c199c4cdf9f09d7cd))

- **tooling**: Keep harness tests to the behaviour they guard
  ([`cb679d6`](https://github.com/BuckanovNikita/cveta2/commit/cb679d6f3da490d28c5a2c7d1965e5d738181ce2))

- **upload**: Parametrize upload and S3 tests and drop duplicates
  ([`cf081e7`](https://github.com/BuckanovNikita/cveta2/commit/cf081e7d1f18e4ccc62d28d4d8fb1d34f4158c85))


## v0.13.1 (2026-11-02)

### Bug Fixes

- Normalize shared personal-workspace identities
  ([`962fad5`](https://github.com/BuckanovNikita/cveta2/commit/962fad53b279c4a57f0460c6e9de8dd2f11bb772))


## v0.13.0 (2026-11-02)

### Documentation

- Close cleanup release delivery and convergence
  ([`9d64379`](https://github.com/BuckanovNikita/cveta2/commit/9d643792cfcb0abfbef00658a797fcce43b0d628))

- Standardize cross-host instruction imports
  ([`039efac`](https://github.com/BuckanovNikita/cveta2/commit/039efacc2f1dadb892cef6bbc46b00372987ae79))

### Features

- Manage datasets with authoritative shared project configuration
  ([`57c751f`](https://github.com/BuckanovNikita/cveta2/commit/57c751f1cceeb6e546c86e30e7c2937835e8c7b1))

### Testing

- Run worker isolation guard before dependent cases
  ([`cd0ead5`](https://github.com/BuckanovNikita/cveta2/commit/cd0ead51efe9e12b43b15d965285c3cfe220b97d))

### Breaking Changes

- Project identities and dataset policy belong exclusively to the shared configuration. Mixed legacy
  settings require a reviewed migration; personal settings and environment identity overrides cannot
  shadow selected shared mappings.


## v0.12.1 (2026-11-01)

### Bug Fixes

- Preserve incomplete tasks and operational error handling
  ([`bce719b`](https://github.com/BuckanovNikita/cveta2/commit/bce719b4de51dde7bdb656690790f2f50c292346))

### Documentation

- Accept cleanup and live release verification
  ([`fd82293`](https://github.com/BuckanovNikita/cveta2/commit/fd82293e54ca60b19cc56440f4d690ef416d5a38))

- Prepare verified cleanup patch release
  ([`c66e7c1`](https://github.com/BuckanovNikita/cveta2/commit/c66e7c1ee62940314ed30eefe6876c2f1974fb8e))

- Record cleanup verification and live release blocker
  ([`24d1045`](https://github.com/BuckanovNikita/cveta2/commit/24d1045fe77605d8ed6b092b054c1c2a283d23ac))

- Record fetch diagnostics acceptance and release receipts
  ([`d1a40ac`](https://github.com/BuckanovNikita/cveta2/commit/d1a40ac3f325f13b25345318b799d66c1f185310))


## v0.12.0 (2026-10-29)

### Features

- Speed up fetches and expose safe CVAT request diagnostics
  ([`bc03d40`](https://github.com/BuckanovNikita/cveta2/commit/bc03d408ed4685852a1280a6458af141d33a123d))


## v0.11.1 (2026-10-21)

### Documentation

- Checkpoint specification and review history before consolidation
  ([`af0073e`](https://github.com/BuckanovNikita/cveta2/commit/af0073e5bd8a8799f0cfd322cfb27c8efd7b747d))

- Consolidate current specification into a recoverable baseline
  ([`e690227`](https://github.com/BuckanovNikita/cveta2/commit/e69022727a73747bbd5723e34fa96b093f42c34c))

- Prepare explicit cleanup patch release
  ([`313d4c8`](https://github.com/BuckanovNikita/cveta2/commit/313d4c82ffd0ee4f8f0f04b5e893bfa5c2e48005))

- Record cleanup verification and completed delivery
  ([`456463b`](https://github.com/BuckanovNikita/cveta2/commit/456463b937f5264ca238f309a8b4d2da95a07303))

- Record dataset publication acceptance and releases
  ([`6af3e18`](https://github.com/BuckanovNikita/cveta2/commit/6af3e18aa7db27049a94005c0e736669893076fa))

### Refactoring

- Separate upload, transport and interface responsibilities
  ([`db4514c`](https://github.com/BuckanovNikita/cveta2/commit/db4514c05f6652b4ed96020d7b1e4d7feb43db0d))


## v0.11.0 (2026-10-20)

### Documentation

- Record Python compatibility release delivery
  ([`0509c7f`](https://github.com/BuckanovNikita/cveta2/commit/0509c7fdb3e7a7c4d7c59f48bb29af675277b2ec))

### Features

- Add dataset verification and reviewed ClearML publication
  ([`78138b8`](https://github.com/BuckanovNikita/cveta2/commit/78138b80af33e2651711b399cd428aad646b431c))

### Breaking Changes

- Fetch no longer publishes to ClearML. Remove --no-clearml, publish_clearml, setup-clearml and
  automatic publication configuration; prepare with verify --bundle and publish separately with
  upload-dataset.


## v0.10.0 (2026-10-15)

### Documentation

- Align Python lifecycle within native Spec Kit
  ([`9f100d0`](https://github.com/BuckanovNikita/cveta2/commit/9f100d030dc8ab4fc5ff89d8310ac6fd68c3fe92))

- Keep portable usage skill current
  ([`00a6063`](https://github.com/BuckanovNikita/cveta2/commit/00a6063f3a4eef2a817b9d75ed1ebe084fc208a9))

- Record clean architecture delivery
  ([`6cb911b`](https://github.com/BuckanovNikita/cveta2/commit/6cb911b49b7b55fdd9679084624f5fa03f567047))

- Record Python workflow delivery evidence
  ([`d93cb81`](https://github.com/BuckanovNikita/cveta2/commit/d93cb8124b13bc0a581432ac6d1bd79cea09ce73))

### Features

- Support only Python 3.12 and 3.13
  ([`7f91109`](https://github.com/BuckanovNikita/cveta2/commit/7f91109ddd36e85ff7912fddafb7136d6700959b))

### Breaking Changes

- Python 3.10 and 3.11 are no longer supported. Python 3.14 and later are excluded.


## v0.9.1 (2026-10-14)

### Bug Fixes

- **architecture**: Enforce inward dependencies and explicit effects
  ([`d67a83a`](https://github.com/BuckanovNikita/cveta2/commit/d67a83aed079dbc484c5e57678800e850687a4ed))

### Documentation

- Record fetch skip validation delivery
  ([`253c5c1`](https://github.com/BuckanovNikita/cveta2/commit/253c5c18ccb483cdf0aa1e575b1a4a42419f0ef5))


## v0.9.0 (2026-10-12)

### Documentation

- Record polygon bounding box verification and release
  ([`cff0a95`](https://github.com/BuckanovNikita/cveta2/commit/cff0a95ad5af205a572dc53d66fe52869e8278eb))

### Features

- Accept completed annotation jobs before project fetch
  ([`a1e92b9`](https://github.com/BuckanovNikita/cveta2/commit/a1e92b98f04d7965b79b2ea6b561a17d83aeb50f))


## v0.8.0 (2026-10-12)

### Features

- Convert standalone CVAT polygons to bounding boxes
  ([`41c045e`](https://github.com/BuckanovNikita/cveta2/commit/41c045e76757b6af65687fe7da49a4e7aa30218d))


## v0.7.0 (2026-10-06)

### Bug Fixes

- Resolve reviewed CVAT, dataset and interface failures
  ([`a6d3d66`](https://github.com/BuckanovNikita/cveta2/commit/a6d3d6672b918649a9a2442527872041a56ac22c))

### Breaking Changes

- Ambiguous names require IDs; legacy upload manifests no longer authorize resume; repeated COCO
  export replaces metadata-owned output; noncanonical S3 destinations reject; doctor exits nonzero
  when required configuration checks fail.


## v0.6.0 (2026-09-06)

### Documentation

- Describe the shared-stand integration topology and the agent-infra block
  ([`1717184`](https://github.com/BuckanovNikita/cveta2/commit/17171844f1f5daf7c282be16b50a47f0753a5eab))

- Make SSH keepalives the default for gated pushes
  ([`82b5087`](https://github.com/BuckanovNikita/cveta2/commit/82b5087b9b52154dfe8630e21a35ca18d834f52f))

- Sweep retired infra tokens after the shared-stand migration
  ([`1a77d1f`](https://github.com/BuckanovNikita/cveta2/commit/1a77d1fe48fe742c186c5e04c982c1afd5ae5da6))

### Features

- **integration**: ClearML tests on the shared stand and the keep slot in the gate
  ([`141322e`](https://github.com/BuckanovNikita/cveta2/commit/141322ee748ebeceaffe63b1d77835401a942900))

- **integration**: Mint the run tag through the skill and read credentials from the project Secrets
  ([`3037a2a`](https://github.com/BuckanovNikita/cveta2/commit/3037a2a50727d2b832f01a26f114d9fca84e995d))

- **integration**: Run against the shared MinIO and CVAT stands with no Compose
  ([`a9b7c56`](https://github.com/BuckanovNikita/cveta2/commit/a9b7c56b0d3d96ae16391396ccad2ae8a767fea1))

### Refactoring

- **integration**: Cvat_stand verifies membership instead of self-registering and drops --stale
  ([`705586b`](https://github.com/BuckanovNikita/cveta2/commit/705586bed067af909cf973c9e41da429507a1849))


## v0.5.4 (2026-09-05)

### Bug Fixes

- Close the verified defects from the fetch, upload and convert audit
  ([`5eaf98f`](https://github.com/BuckanovNikita/cveta2/commit/5eaf98f29ec3c365e198be55cc3262613901546b))

### Documentation

- **skills**: Clarify CVAT task workflows
  ([`512e0e0`](https://github.com/BuckanovNikita/cveta2/commit/512e0e03063af3132fc8047f920c48eadf544cdd))


## v0.5.3 (2026-09-04)

### Bug Fixes

- Isolate network settings between parallel callers
  ([`547756b`](https://github.com/BuckanovNikita/cveta2/commit/547756b31a61adccee227a265b1500e9f408c234))

### Testing

- Align integration cache freshness contract
  ([`ca2f0a8`](https://github.com/BuckanovNikita/cveta2/commit/ca2f0a8ad72934130beabbba1409b130f030d449))

- Run integration tests against the cluster CVAT stand
  ([`13371d2`](https://github.com/BuckanovNikita/cveta2/commit/13371d2993e5ef808032f93ca38537d3e315e9f3))

- Stop unit runs from spending the stand's anonymous request budget
  ([`6e34697`](https://github.com/BuckanovNikita/cveta2/commit/6e34697bac4e81a3a57744ec1e934599c14600ad))

- Strengthen path conversion mutation coverage
  ([`40c0038`](https://github.com/BuckanovNikita/cveta2/commit/40c00381a0ecef40674d0b2c997ec4b1815eb632))


## v0.5.2 (2026-09-04)

### Bug Fixes

- Harden dataset and configuration workflows
  ([`62cad9d`](https://github.com/BuckanovNikita/cveta2/commit/62cad9dd7c385ab1380b0672f4a77f2c83c2538e))


## v0.5.1 (2026-09-02)

### Bug Fixes

- Close the remaining verified defects in resolution, config paths and I/O
  ([`33c55bb`](https://github.com/BuckanovNikita/cveta2/commit/33c55bbca2630e301eb7b5aa0a7946c5068120a7))

- Correct ten verified defects found by the project-wide review
  ([`c63853f`](https://github.com/BuckanovNikita/cveta2/commit/c63853f0a61abbbd29aa25c7bf6ef283bed08b50))

- **scripts**: Let the integration stack honour INTEGRATION_USER and port env overrides
  ([`f54e21d`](https://github.com/BuckanovNikita/cveta2/commit/f54e21d6b8cda5b8c74182313b2e996fe5965624))

### Documentation

- Describe the upload refusal of unreachable images and list-form names
  ([`f501542`](https://github.com/BuckanovNikita/cveta2/commit/f50154240efb904ba04464945293e89995960be6))

- Fix the miscounted out-of-scope list in the mutation-testing skill
  ([`341131b`](https://github.com/BuckanovNikita/cveta2/commit/341131bbf144acf0a1e97168f32eeabf8e137018))

- Remove restated prose and collapse cross-document duplication
  ([`a2cf8ca`](https://github.com/BuckanovNikita/cveta2/commit/a2cf8ca749ae7151b0ddac8a0ad8730f7395097e))

### Refactoring

- Remove duplicated logic and needless indirection found by the review
  ([`a63f8bc`](https://github.com/BuckanovNikita/cveta2/commit/a63f8bce4bbd145528c11636726c5a67177186ee))

### Testing

- Kill the two survivors the full mutation profile found
  ([`0e47759`](https://github.com/BuckanovNikita/cveta2/commit/0e4775993bdb1b6c6c255c19bcc7ffe443df0ad6))


## v0.5.0 (2026-08-28)

### Documentation

- Describe task_id ordering and the cache's status-only freshness
  ([`6742b71`](https://github.com/BuckanovNikita/cveta2/commit/6742b710a38b424d824ae6b075ea5337a8864baa))

### Features

- Order tasks by task_id instead of task_updated_date
  ([`8e3ba4f`](https://github.com/BuckanovNikita/cveta2/commit/8e3ba4fb48d1c12f01f82dfcf5d807062c16ae2d))

### Testing

- Close the sibling-CSV gaps and re-triage the mutation allowlist
  ([`c79916e`](https://github.com/BuckanovNikita/cveta2/commit/c79916ebf25439b8e90d91c045d85be1620f0ef5))

- **integration**: Expect Cveta2Error from drop_label_annotations
  ([`7acea36`](https://github.com/BuckanovNikita/cveta2/commit/7acea365bc4c002d4575f9d4af96da08bb95c729))

- **integration**: Pin the label-edit premise against a live CVAT
  ([`b2a6b57`](https://github.com/BuckanovNikita/cveta2/commit/b2a6b57db36b1bf29ae1af7ddeb346f21301a659))

### Breaking Changes

- `merge --by-time` is renamed to `--by-task` and now resolves conflicts by task_id rather than
  task_updated_date; the Python API's `cveta2.merge(by_time=)` becomes `by_task=`.
  `WhatsNewResult.cutoff` changes from an ISO date string to an int task id and `updated_task_ids`
  is gone, as is the client's `list_tasks_completed_after` (replaced by `list_new_completed_tasks`).


## v0.4.0 (2026-08-23)

### Bug Fixes

- Replace silent failures and leaking exception types with domain errors
  ([`6474b41`](https://github.com/BuckanovNikita/cveta2/commit/6474b41ae717e4f20736e6c02cd8c27c40d50bee))

- **client**: Stop a throttled size read from re-uploading task data
  ([`251c218`](https://github.com/BuckanovNikita/cveta2/commit/251c2181f8c963764047a6b5877f8607d4bee3e6))

- **commands**: Qualify echoed -p with the session organization
  ([`b0f9cc3`](https://github.com/BuckanovNikita/cveta2/commit/b0f9cc3397aa8196a7576ba337bc0d8d9761392d))

- **s3-sync**: Describe the projects it actually covers
  ([`22b47bd`](https://github.com/BuckanovNikita/cveta2/commit/22b47bdd43858b1f061c5e11e04176617339f89f))

- **scripts**: Put scripts/ under ruff and mypy, and prune dead suppressions
  ([`cdfe309`](https://github.com/BuckanovNikita/cveta2/commit/cdfe30938f2e98c4759e17780fd708384a483d33))

### Documentation

- Split the README reference into docs/ and correct what had drifted
  ([`f200948`](https://github.com/BuckanovNikita/cveta2/commit/f200948bbdcf4e0c6187e59a557626b5ae204fad))

### Features

- **upload**: Honour cache.images_root when resolving local images
  ([`340a027`](https://github.com/BuckanovNikita/cveta2/commit/340a0272a631330aaa50342e4dfeb0415fe4dbe0))

### Refactoring

- Collapse repeated parameter tuples and share duplicated orchestration
  ([`d52426d`](https://github.com/BuckanovNikita/cveta2/commit/d52426d3acb7aefecbe58918a33c35ba8cfdddb0))

### Testing

- Check the docs against the code
  ([`151a410`](https://github.com/BuckanovNikita/cveta2/commit/151a4103fe20155c2c2554f6ab05be8f13487876))

- Cover cveta2 ignore, make three tests able to fail, and dedup fixtures
  ([`392c27e`](https://github.com/BuckanovNikita/cveta2/commit/392c27ef7be615e1eb14ba0b4fc1f0056c457dc2))

- Split test_convert.py along the three modules it covers
  ([`4b21412`](https://github.com/BuckanovNikita/cveta2/commit/4b2141234b67e764099dd4205347380a2dad5e6d))


## v0.3.0 (2026-08-21)

### Bug Fixes

- **convert**: Emit job_stage/job_state instead of the removed task_status
  ([`f25b0f3`](https://github.com/BuckanovNikita/cveta2/commit/f25b0f3cc6bd40ea344c50cf42a41026be4cd780))

- **integration**: Make the stack work against CVAT v2.59.1
  ([`26471ad`](https://github.com/BuckanovNikita/cveta2/commit/26471adf23e6a5704c9a09cf7f5214e5fdc93fdd))

### Features

- Replace task_status with per-job job_stage and job_state
  ([`f50c5b1`](https://github.com/BuckanovNikita/cveta2/commit/f50c5b1bb388d10b1ba1ce26b90b69bb732f4552))

### Testing

- **integration**: Pin CVAT's finished-task rule against a live server
  ([`e865648`](https://github.com/BuckanovNikita/cveta2/commit/e865648efbc9e55f600eee76f1013ab88ba91665))

### Breaking Changes

- The `task_status` column is gone from dataset.csv, obsolete.csv, in_progress.csv and deleted.csv,
  replaced by `job_stage` and `job_state`. `whats_new` requires the new columns, so a CSV fetched
  before this change must be refetched.


## v0.2.1 (2026-08-21)

### Performance Improvements

- **fetch**: Make a single-task fetch cost the task, not the project
  ([`2c76e08`](https://github.com/BuckanovNikita/cveta2/commit/2c76e0883442b865b9884e0136614188176feb5c))

### Testing

- **fetch**: Close the mutation gaps the single-task fast path opened
  ([`2cf7582`](https://github.com/BuckanovNikita/cveta2/commit/2cf7582e193889cfeb241505efa2025ea7fe504e))


## v0.2.0 (2026-08-16)

### Bug Fixes

- **upload**: Report a task with no attached data as empty, not as an error
  ([`1652ce2`](https://github.com/BuckanovNikita/cveta2/commit/1652ce25a114153f7afe6db8677ef85c01bf35ab))

### Features

- **doctor**: Repair shared-cache permissions with `doctor --cache`
  ([`df85689`](https://github.com/BuckanovNikita/cveta2/commit/df85689f81d07e13dee05f3427a83e91d8069611))

- **retry**: Retry 429 and 5xx, and never repeat an ambiguous write
  ([`bcc8932`](https://github.com/BuckanovNikita/cveta2/commit/bcc8932dd200ffe0c8eaf456a1e1373399edc592))

- **transfer**: Run S3 and CVAT work concurrently
  ([`5eee206`](https://github.com/BuckanovNikita/cveta2/commit/5eee2069c0cea6526ee3390bce71c6221acc9032))

- **upload**: Continue an interrupted upload with --resume
  ([`f58d818`](https://github.com/BuckanovNikita/cveta2/commit/f58d8184345522322aac1927054479b9a1842086))

### Testing

- **integration**: Prove concurrency and resume against a live CVAT
  ([`873822a`](https://github.com/BuckanovNikita/cveta2/commit/873822a09e73457b132ec7095e2036bb1a1cf5b2))


## v0.1.1 (2026-08-15)

### Bug Fixes

- **integration**: Resolve the compose directory with dirname
  ([`6ae6bfb`](https://github.com/BuckanovNikita/cveta2/commit/6ae6bfb143e424f89db713362cc91cf8182e3828))

- **packaging**: Drop the vendored CVAT submodule
  ([`cf3d6c0`](https://github.com/BuckanovNikita/cveta2/commit/cf3d6c0336ca07164a53e37547a040a36c1e4151))

### Documentation

- Fix the commit skill's layer map and name the mutation gate
  ([`f2a8b6b`](https://github.com/BuckanovNikita/cveta2/commit/f2a8b6b3e3d769f0fac2d7bbab77e5efdec6c990))


## v0.1.0 (2026-08-13)

- Initial Release
