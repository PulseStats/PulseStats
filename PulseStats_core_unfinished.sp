#include <sourcemod>
#include <socket>
#include <json>

AsyncSocket g_Socket = null;

ConVar g_cvIP;
ConVar g_cvPort;
ConVar g_cvToken;

GlobalForward g_fwdOnPulseStatsStarted;

bool g_bServerAuthenticated = false;

int g_iLastRequestID = 0;

enum ValueType
{
	INT,
	BOOL,
	FLOAT,
	STRING
};

enum struct ServerConfig
{
	char key[32];
	char value[32];
	ValueType type;
}

enum struct ServerInfo
{
	int id;
	char version[15];
	int last_seq;
	float heartbeat; // Maximum idle seconds allowed for the server (There has to be a request every now and then)
}

ServerInfo g_ServerInfo;

StringMap g_smOverridenEvents; // We don't want overriden events to fire.

typedef RequestCallback = function void (int request_id, const char[] response, int response_len);

methodmap RequestManager
{
	public static native void Register	(const char[] request_data, int request_id = -1, RequestCallback callback = INVALID_FUNCTION);
	public static native void Push		(const char[] request_data, int request_id = -1, RequestCallback callback = INVALID_FUNCTION);
	public static native void Get		(const char[] request_data, int request_id = -1, RequestCallback callback = INVALID_FUNCTION);
	public static native void Trigger	(const char[] request_data, int request_id = -1, RequestCallback callback = INVALID_FUNCTION);
	public static native void Ping		();
};

public Plugin myinfo =
{
	name		= "PulseStats (Core)",
	author		= "Dolly",
	description	= "Main SP file for PulseStats",
	version		= "1.0.0",
	url			= "https://github.com/Dolly132/PulseStats"
};

public APLRes AskPluginLoad2(Handle plugin, bool late, char[] error, int err_max)
{
	g_fwdOnPulseStatsStarted = new GlobalForward("PulseStats_OnStart", ET_Ignore, Param_Cell);

	CreateNative("RequestManager.Register", Native_RegisterRequest);
	CreateNative("RequestManager.Push", 	Native_PushRequest);
	CreateNative("RequestManager.Get", 		Native_GetRequest);
	CreateNative("RequestManager.Trigger", 	Native_TriggerRequest);
	CreateNative("RequestManager.Ping", 	Native_PingRequest);

	return APLRes_Success;
}

int Native_RegisterRequest(Handle plugin, int num_params)
{
	if (num_params < 3)
		ThrowNativeError(1, "Expected 3 paramters, got %d", num_params);

	int data_length;
	GetNativeStringLength(1, data_length);
	if (data_length <= 0)
		return 0;

	char[] request_data = new char[data_length];
	GetNativeString(1, request_data, data_length);

	int err_maxlen = GetNativeCell(3);
	char[] error_buf = new char[err_maxlen];
	GetNativeString(2, error_buf, err_maxlen);

	SetNativeString(2, error_buf, err_maxlen);
}

public void OnPluginStart()
{
	g_cvIP = CreateConVar("sm_pulsestats_ip", "127.0.0.1", "PulseStats Python Server IP", FCVAR_PROTECTED);
	g_cvPort = CreateConVar("sm_pulsestats_port", "27632", "PulseStats Python Server Port", FCVAR_PROTECTED);
	g_cvToken = CreateConVar("sm_pulsestats_server_token", "XXXXXXXXXX", "This server's secret token from the database.", FCVAR_PROTECTED);

	AutoExecConfig();
}

public void OnConfigsExecuted()
{
	ConnectToServer();
}

void ConnectToServer()
{
	if (g_Socket)
		CloseSocket(g_Socket);

	char ip[32];
	g_cvIP.GetString(ip, sizeof(ip));

	int port = g_cvPort.IntValue;

	g_Socket = new Socket(SOCKET_TCP, OnSocketServerError);

	g_Socket.Bind(ip, port);

	g_Socket.Connect(
		OnSocketConnect, OnSocketReceive, OnSocketDisconnect,
		ip, port
	);
}

void OnSocketConnect(Socket socket, any arg)
{
	// Socket got connected, we need to authenticate this server using a secret token though.
	char token[256];
	g_cvToken.GetString(token, sizeof(token));

	char data[sizeof(token) + 12];
	FormatEx(data, sizeof(data), "{\"token\": \"%s\"}", token);

	// If this server is not authenticated (Because of a wrong token), OnSocketDisconnect will be called.
	socket.Send(data);
}

void OnSocketReceive(Socket socket, const char[] receiveData, const int dataSize, any arg)
{
	// This is where the response of the pulsestats server sends to us.

	// First response from the server is gonna be the authentication result, check if the token we sent is valid or not.
	if (!g_bServerAuthenticated)
	{
		HandleServerAuthentication(socket, receiveData, dataSize);
		return;
	}

	// This game server is authenticated and is ready to receive responses from the pulsestats server.
	
}

void OnSocketDisconnect(Socket socket, any arg)
{
	LogMessage("OnSocketDisconnect(): something wrong happened or server was not authenticated");
}

void OnSocketError(Socket socket, const int errorType, const int errorNum, any arg)
{
	SetFailState("OnSocketServerError(): Error Type: %d, Error Num: %d", errorType, errorNum);
}

void HandleServerAuthentication(Socket socket, const char[] receiveData, const int dataSize)
{
	JSON_Object json = json_decode(receiveData);
	if (!json)
	{
		CloseSocket(socket);
		return;
	}

	bool success = json.GetBool("success", false);
	if (!success)
	{
		CloseSocket(socket);
		return;
	}

	g_bServerAuthenticated = true;

	int id = json.GetInt("id", -1);
	if (id == -1)
	{
		CloseSocket(socket);
		return;
	}

	g_ServerInfo.id = id;

	json.GetString("version", g_ServerInfo.version, sizeof(ServerInfo::version));

	g_ServerInfo.last_seq = json.GetInt("last_seq", 0);
	g_ServerInfo.heartbeat = json.GetFloat("heartbeat", 3600.0);

	Call_StartForward(g_fwdOnPulseStatsStarted);
	Call_PushCell(socket);
	Call_Finish();
}

void CloseSocket(Socket socket)
{
	socket.Disconnect();
	delete socket;
}
