import {
  __getLink,
  __request,
  applySideEffect,
  configureRouter,
  navigate,
  subscribeServerData,
  convertToUrlString,
  FetchErrorBase,
  handleOutputFormat,
  processUrlParams,
  ServerURLSearchParams,
  ServerURL,
} from "../../api";

// Mock fetch globally
global.fetch = jest.fn();

describe("FetchErrorBase", () => {
  it("should create an instance with correct properties", () => {
    const error = new FetchErrorBase(404, "Not Found");
    expect(error).toBeInstanceOf(Error);
    expect(error.statusCode).toBe(404);
    expect(error.body).toBe("Not Found");
    expect(error.message).toBe("Error 404: Not Found");
  });
});

describe("convertToUrlString", () => {
  it("should convert various types to string", () => {
    const testCases = [
      { input: "test", expected: "test" },
      { input: 123, expected: "123" },
      { input: true, expected: "true" },
      { input: new Date("2024-01-01"), expected: "2024-01-01T00:00:00.000Z" },
      { input: null, expected: undefined },
      { input: undefined, expected: undefined },
    ];

    testCases.forEach(({ input, expected }) => {
      expect(convertToUrlString(input)).toBe(expected);
    });
  });
});

describe("processUrlParams", () => {
  it("should process single value parameters", () => {
    const params = {
      name: "John",
      age: 30,
      active: true,
    };

    const result = processUrlParams(params);
    expect(result.toString()).toBe("name=John&age=30&active=true");
  });

  it("should handle array parameters", () => {
    const params = {
      tags: ["javascript", "typescript"],
      ids: [1, 2, 3],
    };

    const result = processUrlParams(params);
    expect(result.toString()).toBe(
      "tags=javascript&tags=typescript&ids=1&ids=2&ids=3",
    );
  });

  it("should skip null and undefined values", () => {
    const params = {
      name: "John",
      age: null,
      city: undefined,
      active: true,
    };

    const result = processUrlParams(params);
    expect(result.toString()).toBe("name=John&active=true");
  });

  it("should handle empty objects", () => {
    const params = {};
    const result = processUrlParams(params);
    expect(result.toString()).toBe("");
  });
});

describe("handleOutputFormat", () => {
  it("should handle text format", async () => {
    const mockResponse = {
      text: jest.fn().mockResolvedValue("Hello World"),
    };

    const result = await handleOutputFormat(
      mockResponse as unknown as Response,
      "text",
    );
    expect(result).toBe("Hello World");
    expect(mockResponse.text).toHaveBeenCalled();
  });

  it("should handle raw format", async () => {
    const mockResponse = {
      text: jest.fn(),
      json: jest.fn(),
    };

    const result = await handleOutputFormat(
      mockResponse as unknown as Response,
      "raw",
    );
    expect(result).toBe(mockResponse);
    expect(mockResponse.text).not.toHaveBeenCalled();
    expect(mockResponse.json).not.toHaveBeenCalled();
  });

  it("should handle json format by default", async () => {
    const mockData = { message: "Hello" };
    const mockResponse = {
      json: jest.fn().mockResolvedValue(mockData),
    };

    const result = await handleOutputFormat(
      mockResponse as unknown as Response,
    );
    expect(result).toEqual(mockData);
    expect(mockResponse.json).toHaveBeenCalled();
  });
});

describe("__request", () => {
  beforeEach(() => {
    (global.fetch as jest.Mock).mockClear();
  });

  it("should make a successful GET request", async () => {
    const mockResponse = { data: "test" };
    (global.fetch as jest.Mock).mockResolvedValueOnce({
      status: 200,
      json: jest.fn().mockResolvedValueOnce(mockResponse),
    });

    const result = await __request({
      method: "GET",
      url: "https://api.example.com/data",
    });

    expect(result).toEqual(mockResponse);
    expect(global.fetch).toHaveBeenCalledWith(
      "https://api.example.com/data",
      expect.objectContaining({
        method: "GET",
        headers: expect.objectContaining({
          "Content-Type": "application/json",
        }),
      }),
    );
  });

  it("should handle path parameters correctly", async () => {
    (global.fetch as jest.Mock).mockResolvedValueOnce({
      status: 200,
      json: jest.fn().mockResolvedValueOnce({}),
    });

    await __request({
      method: "GET",
      url: "https://api.example.com/users/{userId}",
      path: { userId: "123" },
    });

    expect(global.fetch).toHaveBeenCalledWith(
      "https://api.example.com/users/123",
      expect.anything(),
    );
  });

  it("should handle query parameters correctly", async () => {
    (global.fetch as jest.Mock).mockResolvedValueOnce({
      status: 200,
      json: jest.fn().mockResolvedValueOnce({}),
    });

    await __request({
      method: "GET",
      url: "https://api.example.com/search",
      query: { q: "test", page: 1 },
    });

    expect(global.fetch).toHaveBeenCalledWith(
      "https://api.example.com/search?q=test&page=1",
      expect.anything(),
    );
  });

  it("should handle JSON body correctly", async () => {
    (global.fetch as jest.Mock).mockResolvedValueOnce({
      status: 200,
      json: jest.fn().mockResolvedValueOnce({}),
    });

    const body = { name: "John", age: 30 };
    await __request({
      method: "POST",
      url: "https://api.example.com/users",
      body,
    });

    expect(global.fetch).toHaveBeenCalledWith(
      "https://api.example.com/users",
      expect.objectContaining({
        method: "POST",
        headers: expect.objectContaining({
          "Content-Type": "application/json",
        }),
        body: JSON.stringify(body),
      }),
    );
  });

  it("should handle form-data body correctly", async () => {
    (global.fetch as jest.Mock).mockResolvedValueOnce({
      status: 200,
      json: jest.fn().mockResolvedValueOnce({}),
    });

    const body = { name: "John", age: 30 };
    await __request({
      method: "POST",
      url: "https://api.example.com/users",
      body,
      mediaType: "multipart/form-data",
    });

    expect(global.fetch).toHaveBeenCalledWith(
      "https://api.example.com/users",
      expect.objectContaining({
        method: "POST",
        body: expect.any(FormData),
      }),
    );

    const calledBody = (global.fetch as jest.Mock).mock.calls[0][1].body;
    expect(calledBody).toBeInstanceOf(FormData);
    expect(calledBody.get("name")).toBe("John");
    expect(calledBody.get("age")).toBe("30");
  });

  it("should handle custom error responses", async () => {
    const errorBody = { message: "Not Found", code: "RESOURCE_NOT_FOUND" };
    (global.fetch as jest.Mock).mockResolvedValueOnce({
      status: 404,
      json: jest.fn().mockResolvedValueOnce(errorBody),
    });

    class CustomError extends FetchErrorBase<typeof errorBody> {}

    try {
      await __request({
        method: "GET",
        url: "https://api.example.com/nonexistent",
        errors: {
          404: CustomError,
        },
      });
      fail("Expected error to be thrown");
    } catch (error) {
      expect(error).toBeInstanceOf(CustomError);
      expect(error.statusCode).toBe(404);
      expect(error.body).toEqual(errorBody);
      expect(error.message).toBe(`Error 404: ${JSON.stringify(errorBody)}`);
    }
  });

  it("should handle generic error responses with JSON body", async () => {
    const errorBody = "Internal Server Error";
    (global.fetch as jest.Mock).mockResolvedValueOnce({
      status: 500,
      text: jest.fn().mockResolvedValueOnce(errorBody),
    });

    try {
      await __request({
        method: "GET",
        url: "https://api.example.com/error",
      });
      fail("Expected error to be thrown");
    } catch (error) {
      expect(error).toBeInstanceOf(FetchErrorBase);
      expect(error.statusCode).toBe(500);
      expect(error.body).toEqual(errorBody);
      expect(error.message).toBe(`Error 500: ${errorBody}`);
    }
  });

  it("should handle network errors with proper error body", async () => {
    const networkError = new Error("Network Error");
    (global.fetch as jest.Mock).mockRejectedValueOnce(networkError);

    try {
      await __request({
        method: "GET",
        url: "https://api.example.com/network-error",
      });
      fail("Expected error to be thrown");
    } catch (error) {
      expect(error).toBeInstanceOf(FetchErrorBase);
      expect(error.statusCode).toBe(-1);
      expect(error.body).toBe(networkError.toString());
      expect(error.message).toBe(`Error -1: ${networkError.toString()}`);
    }
  });

  it("should parse error JSON even when request format is raw", async () => {
    const errorBody = { message: "Not Found", details: "Resource does not exist" };
    (global.fetch as jest.Mock).mockResolvedValueOnce({
      status: 404,
      json: jest.fn().mockResolvedValueOnce(errorBody),
    });

    class CustomError extends FetchErrorBase<typeof errorBody> {}

    try {
      await __request({
        method: "GET",
        url: "https://api.example.com/nonexistent",
        outputFormat: "raw",
        errors: {
          404: CustomError,
        },
      });
      fail("Expected error to be thrown");
    } catch (error) {
      expect(error).toBeInstanceOf(CustomError);
      expect(error.statusCode).toBe(404);
      // Verify the error body was properly parsed as JSON despite raw format
      expect(error.body).toEqual(errorBody);
      expect(error.message).toBe(`Error 404: ${JSON.stringify(errorBody)}`);
    }
  });
});

describe("applySideEffect", () => {
  it("should apply side effect and return result", async () => {
    const mockApiFunction = jest.fn().mockResolvedValue({
      sideeffect: { count: 1 },
      passthrough: { message: "Success" },
    });

    const mockSetControllerState = jest.fn();

    const wrappedFunction = applySideEffect(
      mockApiFunction,
      mockSetControllerState,
    );
    const result = await wrappedFunction("arg1", "arg2");

    expect(mockApiFunction).toHaveBeenCalledWith("arg1", "arg2");
    expect(mockSetControllerState).toHaveBeenCalledWith({ count: 1 });
    expect(result).toEqual({
      sideeffect: { count: 1 },
      passthrough: { message: "Success" },
    });
  });
});

describe("__getLink", () => {
  it("should generate correct URL with path and query parameters", () => {
    const url = __getLink({
      rawUrl: "https://api.example.com/users/{userId}/posts/{postId}",
      pathParameters: {
        userId: "123",
        postId: "456",
      },
      queryParameters: {
        sort: "date",
        order: "desc",
      },
    });

    expect(url).toBe(
      "https://api.example.com/users/123/posts/456?sort=date&order=desc",
    );
  });

  it("should ignore undefined query parameters", () => {
    const url = __getLink({
      rawUrl: "https://api.example.com/users",
      pathParameters: {},
      queryParameters: {
        name: "John",
        age: undefined,
      },
    });

    expect(url).toBe("https://api.example.com/users?name=John");
  });
});

describe("ServerURL", () => {
  describe("path handling", () => {
    const pathTests = [
      ["simple path", "foo/bar", undefined, "/foo/bar"],
      ["absolute path", "/foo/bar", undefined, "/foo/bar"],
      ["with base", "foo/bar", "/base/", "/base/foo/bar"],
      ["with base no slash", "foo/bar", "/base", "/base/foo/bar"],
      ["absolute with base", "/foo/bar", "/base/", "/foo/bar"],
      ["with dots", "../foo/bar", "/base/path/", "/base/foo/bar"],
      ["empty path", "", undefined, "/"],
    ];

    it.each(pathTests)("%s", (_, path, base, expected) => {
      const url = new ServerURL(path, base);
      expect(url.pathname).toBe(expected);
    });
  });

  describe("search params", () => {
    it("should handle search parameters", () => {
      const url = new ServerURL("foo/bar?a=1&b=2");
      expect(url.pathname).toBe("/foo/bar");
      expect(url.search).toBe("?a=1&b=2");
    });

    it("should allow setting search", () => {
      const url = new ServerURL("foo/bar");
      url.search = "a=1&b=2";
      expect(url.search).toBe("?a=1&b=2");
    });
  });

  describe("pathname setter", () => {
    it("should normalize paths", () => {
      const url = new ServerURL("/foo/bar");
      url.pathname = "baz/qux";
      expect(url.pathname).toBe("/baz/qux");
    });
  });

  describe("toString", () => {
    it("should combine pathname and search", () => {
      const url = new ServerURL("foo/bar?a=1");
      expect(url.toString()).toBe("/foo/bar?a=1");
    });
  });
});

describe("ServerURLSearchParams", () => {
  describe("constructor", () => {
    it("should handle string input", () => {
      const params = new ServerURLSearchParams("a=1&b=2");
      expect(params.toString()).toBe("a=1&b=2");
    });

    it("should handle object input", () => {
      const params = new ServerURLSearchParams({ a: "1", b: "2" });
      expect(params.toString()).toBe("a=1&b=2");
    });

    it("should handle array values", () => {
      const params = new ServerURLSearchParams({ a: ["1", "2"], b: "3" });
      expect(params.toString()).toBe("a=1&a=2&b=3");
    });
  });

  describe("append", () => {
    it("should append values", () => {
      const params = new ServerURLSearchParams();
      params.append("a", "1");
      params.append("a", "2");
      expect(params.toString()).toBe("a=1&a=2");
    });
  });

  describe("toString", () => {
    it("should encode special characters", () => {
      const params = new ServerURLSearchParams();
      params.append("a", "hello world");
      params.append("b", "1+2=3");
      expect(params.toString()).toBe("a=hello%20world&b=1%2B2%3D3");
    });
  });
});

describe("client router helpers", () => {
  const listeners = new Map<string, Set<(event: any) => void>>();
  const fakeWindow: any = {
    addEventListener: (name: string, listener: (event: any) => void) => {
      if (!listeners.has(name)) listeners.set(name, new Set());
      listeners.get(name)!.add(listener);
    },
    removeEventListener: (name: string, listener: (event: any) => void) => {
      listeners.get(name)?.delete(listener);
    },
    location: { assign: jest.fn(), replace: jest.fn() },
  };
  const dispatch = (name: string, detail: unknown) =>
    listeners.get(name)?.forEach((listener) => listener({ detail }));

  beforeEach(() => {
    (global as any).window = fakeWindow;
    listeners.clear();
    delete fakeWindow.__MOUNTAINEER_ROUTER__;
    delete fakeWindow.__MOUNTAINEER_ROUTER_OPTIONS__;
    fakeWindow.location.assign.mockClear();
    fakeWindow.location.replace.mockClear();
  });

  afterAll(() => {
    delete (global as any).window;
  });

  it("delivers only the subscribed controller's render data", () => {
    const received: unknown[] = [];
    const unsubscribe = subscribeServerData("Layout", (value) =>
      received.push(value),
    );

    dispatch("mountaineer:server-data", { Layout: { a: 1 }, Page: { b: 2 } });
    dispatch("mountaineer:server-data", { Page: { b: 3 } });
    unsubscribe();
    dispatch("mountaineer:server-data", { Layout: { a: 4 } });

    expect(received).toEqual([{ a: 1 }]);
  });

  it("navigates through the router once it is running", async () => {
    const router = { navigate: jest.fn(async () => {}), configure: jest.fn() };
    fakeWindow.__MOUNTAINEER_ROUTER__ = router;

    await navigate("/detail/1", { replace: true });

    expect(router.navigate).toHaveBeenCalledWith("/detail/1", { replace: true });
    expect(fakeWindow.location.assign).not.toHaveBeenCalled();
  });

  it("falls back to a full page load without a router", async () => {
    await navigate("/detail/1");
    await navigate("/detail/2", { replace: true });

    expect(fakeWindow.location.assign).toHaveBeenCalledWith("/detail/1");
    expect(fakeWindow.location.replace).toHaveBeenCalledWith("/detail/2");
  });

  it("refuses URLs that would run script instead of loading a page", async () => {
    const router = { navigate: jest.fn(async () => {}), configure: jest.fn() };

    for (const url of ["javascript:alert(1)", " JavaScript:alert(1)", "data:text/html,x"]) {
      await expect(navigate(url)).rejects.toThrow("only follows http and https");
      fakeWindow.__MOUNTAINEER_ROUTER__ = router;
      await expect(navigate(url, { reload: true })).rejects.toThrow(
        "only follows http and https",
      );
      delete fakeWindow.__MOUNTAINEER_ROUTER__;
    }

    expect(fakeWindow.location.assign).not.toHaveBeenCalled();
    expect(router.navigate).not.toHaveBeenCalled();
  });

  it("keeps options set before the router starts", () => {
    configureRouter({ viewTransitions: true });
    configureRouter({ prefetch: false });

    expect(fakeWindow.__MOUNTAINEER_ROUTER_OPTIONS__).toEqual({
      viewTransitions: true,
      prefetch: false,
    });
  });
});
