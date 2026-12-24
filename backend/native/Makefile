# Builds the execution kernel as a shared library. No third-party dependencies.
CXX ?= g++
CXXFLAGS ?= -O2 -std=c++17 -fPIC -Wall -Wextra -Werror
LIB := libmw_kernel.so

all: $(LIB)

$(LIB): mw_kernel.cpp
	$(CXX) $(CXXFLAGS) -shared -o $@ $<

clean:
	rm -f $(LIB)

.PHONY: all clean
