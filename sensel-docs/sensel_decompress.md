# sensel_decompress.h API reference

> **Note**: Sensel shipped this decompression library only as closed binaries (x86-only on macOS). The implementation built from this repository (`sensel-lib/src/sensel_decompress.c`) is the open reimplementation vendored from the MIT-licensed [senseless](https://github.com/tymcode/senseless) project, verified bit-exact against Sensel's original binary. The MIT-licensed [Sensel-Morph-Liberation](https://github.com/GolanLevin/Sensel-Morph-Liberation) project carries a second independent implementation. The compression format itself is documented in [protocol.md](protocol.md).


## Functions

### `senselDecompressFrame`

```c
SENSEL_API SenselStatus WINAPI senselDecompressFrame(
    SENSEL_HANDLE handle,
    unsigned char *frame_data,
    int data_size,
    unsigned char content_mask,
    SenselFrameData *data,
    unsigned int *decompress_bytes_read);
```

**Parameters**

- `handle` — Sensel device handle
- `frame_data` — Raw protocol payload to process
- `data_size` — Size of the payload
- `content_mask` — Content mask as reported for this frame
- `data` — Frame data to store the decompression result
- `decompress_bytes_read` — Will hold the number of bytes read from the payload

**Returns** — SENSEL_OK on success or error

Decompresses the payload pointed to by frame_data and fills the FrameData structure accordingly.

### `senselDecompressionTriggerDetailChange`

```c
SENSEL_API SenselStatus WINAPI senselDecompressionTriggerDetailChange(
    SENSEL_HANDLE handle,
    unsigned char *data);
```

**Parameters**

- `handle` — Sensel device handle
- `data` — Metadata in raw form

**Returns** — SENSEL_OK on success or error

Notifies the decompression engine that a scan detail change was requested

### `senselFreeDecompressionHandle`

```c
SENSEL_API SenselStatus WINAPI senselFreeDecompressionHandle(
    SENSEL_HANDLE handle);
```

**Parameters**

- `handle` — Sensel device handle from which to free the decompression handle

**Returns** — SENSEL_OK on success or error

Frees the decompression handle from the provided device handle

### `senselInitDecompressionHandle`

```c
SENSEL_API SenselStatus WINAPI senselInitDecompressionHandle(
    SENSEL_HANDLE handle,
    unsigned char *data);
```

**Parameters**

- `handle` — Sensel device handle where to allocate decompression handle

**Returns** — SENSEL_OK on success or error

Allocates a decompression handle inside the device handle
