/* Table types for the generated build/dsi_tables.h (see gen_tables.py). */
#ifndef DSI_TYPES_H
#define DSI_TYPES_H
typedef struct { const char *name; const char *type; } FieldDef;
typedef struct { const char *name; const FieldDef *fields; int nfields; } StructDef;
typedef struct { int mid; const char *name; int ntypes; const char *types[4]; } ReplyDef;
typedef struct {
    const char *name, *req_uuid, *reply_uuid;
    int m_set_list;                 /* setNotification(int[]) method id */
    const ReplyDef *replies; int nreplies;
    const int *attrs; int nattrs;   /* attributes to subscribe */
} ServiceDef;
#endif
